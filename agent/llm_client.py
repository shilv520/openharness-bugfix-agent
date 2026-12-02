"""统一 LLM 调用层 —— 自动选协议（Anthropic Messages / OpenAI Chat Completions）。

动机：项目原本到处直接用 OpenAI 的 `/chat/completions` 格式。但用户的端点是
Anthropic 协议（Aliyun MaaS 的 qwen3.8-max，只吃 `/v1/messages` + `x-api-key`），
OpenAI 格式一律 404。为了「换后端不用改一遍业务代码」，把「发一批 messages、
拿回一段 assistant 文本」这件事收敛到一个函数 `llm_complete()`，内部按环境自动选协议：

  - 环境里有 ANTHROPIC_API_KEY + ANTHROPIC_BASE_URL → 走 Anthropic Messages API
  - 否则 → 走 OpenAI Chat Completions（兼容旧的 DEEPSEEK_*/OPENAI_* 配置）

上层的各个 `_call_llm` 只需 `await llm_complete(messages, ...)`，行为保持一致。

Anthropic 侧的两个坑，这里都处理了：
  1. system 是顶层参数，不在 messages 里 → 自动抽取拼接。
  2. 推理模型（qwen3.8-max）先吐 thinking 块再吐 text 块 → 只取 text，忽略 thinking；
     且 max_tokens 要够大（thinking 也计入），否则正文被截断 → 设了下限。
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Tuple

import aiohttp

ANTHROPIC_VERSION = "2023-06-01"

# 推理模型会先产出 thinking token，max_tokens 必须足够大才不至于把正文截断。
# 这是 Anthropic 路径的 max_tokens 下限（调用方给更大值则用更大值）。
# 2026-11-08 4096→32768：repo 级整文件修复（d4j Lang 真语料，单文件
# 500-3000 行 ≈ 12-16k token 输出）在 4096 下必截断（第三轮 8/10
# compile_error 主因）；端点实测 32768 返回 200。上限不垫成本——
# 模型按需用多少生成多少。
_ANTHROPIC_MIN_MAX_TOKENS = 32768

# 单次请求超时（秒）。推理调用较慢，给足时间。
# 120→600：大输出（整文件重写 ~12k token）按 30-60 token/s 要 3-7 分钟，
# 120s 会把合法的长生成掐死在半路。
_REQUEST_TIMEOUT = 600


def _resolve(config: Optional[Dict[str, Any]] = None) -> Tuple[str, str, str, str]:
    """决定用哪种协议 + 凭据。返回 (protocol, api_key, base_url, model)。

    优先级：环境里显式的 ANTHROPIC_*（用户指定后端）> config > 旧 OPENAI/DEEPSEEK 环境。
    只要环境配了 ANTHROPIC_API_KEY + ANTHROPIC_BASE_URL，就一律走 Anthropic，
    忽略 .env 里那份过期的 OPENAI 直连配置。
    """
    config = config or {}

    ak = os.environ.get("ANTHROPIC_API_KEY")
    ab = os.environ.get("ANTHROPIC_BASE_URL")
    if ak and ab:
        model = os.environ.get("ANTHROPIC_MODEL") or config.get("model") or "claude-3-5-sonnet"
        return "anthropic", ak, ab.rstrip("/"), model

    api_key = (config.get("api_key") or config.get("openai_api_key")
               or os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("OPENAI_API_KEY"))
    base_url = (config.get("base_url") or config.get("openai_base_url")
                or os.environ.get("DEEPSEEK_BASE_URL") or os.environ.get("OPENAI_BASE_URL")
                or "https://api.deepseek.com/v1")
    model = (os.environ.get("EVAL_MODEL") or config.get("model")
             or os.environ.get("DEEPSEEK_MODEL") or os.environ.get("OPENAI_MODEL")
             or ("deepseek-chat" if "deepseek" in base_url else "gpt-4o-mini"))
    return "openai", api_key, base_url.rstrip("/"), model


def _to_anthropic_messages(
    messages: List[Dict[str, str]]
) -> Tuple[str, List[Dict[str, str]]]:
    """OpenAI 格式 messages → (system_str, anthropic_messages)。

    - 所有 system 抽出拼成顶层 system 参数
    - 非 assistant 角色（user/tool/…）一律归为 user（Anthropic 基础消息没有 tool 角色）
    - 合并相邻同角色消息，保证 user/assistant 交替（Anthropic 要求）
    """
    system_parts: List[str] = []
    conv: List[Dict[str, str]] = []
    for m in messages:
        role = m.get("role", "user")
        content = m.get("content", "") or ""
        if role == "system":
            if content:
                system_parts.append(content)
            continue
        r = "assistant" if role == "assistant" else "user"
        if conv and conv[-1]["role"] == r:
            conv[-1]["content"] += "\n\n" + content
        else:
            conv.append({"role": r, "content": content})
    if conv and conv[0]["role"] != "user":
        conv.insert(0, {"role": "user", "content": "（请继续）"})
    if not conv:
        conv = [{"role": "user", "content": "（空）"}]
    return "\n\n".join(system_parts), conv


def _extract_anthropic_text(data: Dict[str, Any]) -> str:
    """从 Anthropic 响应里抽正文：只取 content[].type=='text'，忽略 thinking 块。"""
    parts: List[str] = []
    for block in data.get("content", []) or []:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(block.get("text", ""))
    return "".join(parts)


async def _call_anthropic(
    messages: List[Dict[str, str]], api_key: str, base_url: str, model: str,
    max_tokens: int,
) -> str:
    system, conv = _to_anthropic_messages(messages)
    payload: Dict[str, Any] = {
        "model": model,
        "max_tokens": max(max_tokens or 0, _ANTHROPIC_MIN_MAX_TOKENS),
        "messages": conv,
    }
    # 提速开关：推理模型（qwen3.8-max）每次调用 60-150s 几乎全花在 thinking 上。
    # 简单任务（golden bug 修复、分类、摘要）不需要深推理，设 ANTHROPIC_DISABLE_THINKING=1
    # 可降到秒级。实测该端点：Anthropic 原生 thinking={"type":"disabled"} 生效；
    # qwen 原生的 enable_thinking / chat_template_kwargs 两种参数都被忽略（照旧吐 thinking）。
    if os.environ.get("ANTHROPIC_DISABLE_THINKING", "").strip().lower() in ("1", "true", "yes", "on"):
        payload["thinking"] = {"type": "disabled"}
    if system:
        payload["system"] = system
    headers = {
        "x-api-key": api_key,
        "anthropic-version": ANTHROPIC_VERSION,
        "content-type": "application/json",
    }
    async with aiohttp.ClientSession() as session:
        async with session.post(
            f"{base_url}/v1/messages", headers=headers, json=payload,
            timeout=aiohttp.ClientTimeout(total=_REQUEST_TIMEOUT),
        ) as resp:
            raw = await resp.text()
            if resp.status != 200:
                raise RuntimeError(f"Anthropic API error {resp.status}: {raw[:300]}")
            data = json.loads(raw)
            out = _extract_anthropic_text(data)
            if not out:
                raise RuntimeError(
                    f"Anthropic 返回无 text 块 (stop_reason={data.get('stop_reason')})"
                )
            return out


async def _call_openai(
    messages: List[Dict[str, str]], api_key: str, base_url: str, model: str,
    max_tokens: int, temperature: float,
) -> str:
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
    payload = {"model": model, "messages": messages, "max_tokens": max_tokens or 2000,
               "temperature": temperature}
    async with aiohttp.ClientSession() as session:
        async with session.post(
            f"{base_url}/chat/completions", headers=headers, json=payload,
            timeout=aiohttp.ClientTimeout(total=_REQUEST_TIMEOUT),
        ) as resp:
            if resp.status != 200:
                t = await resp.text()
                raise RuntimeError(f"LLM API error {resp.status}: {t[:300]}")
            data = await resp.json()
            return data["choices"][0]["message"]["content"]


def is_llm_configured() -> bool:
    """环境/默认配置里是否有可用的 api_key（供上层做离线降级判断）。"""
    _, key, _, _ = _resolve()
    return bool(key)


async def llm_complete(
    messages: List[Dict[str, str]], *, max_tokens: int = 2000,
    temperature: Optional[float] = None, config: Optional[Dict[str, Any]] = None,
) -> str:
    """统一入口：发 OpenAI 格式 messages，拿回 assistant 文本。自动选协议。

    Args:
        messages: OpenAI 格式 [{"role": "system"/"user"/"assistant"/"tool", "content": ...}]
        max_tokens: 输出上限（Anthropic 路径会被抬到至少 _ANTHROPIC_MIN_MAX_TOKENS）
        temperature: 采样温度（仅 OpenAI 路径生效；Anthropic 推理模型忽略）
        config: 可选的显式配置 {"api_key","base_url","model"}（环境 ANTHROPIC_* 优先于它）

    Raises:
        RuntimeError: 无可用 key、HTTP 非 200、或响应无法解析出正文。
    """
    protocol, key, base, model = _resolve(config)
    if not key:
        raise RuntimeError(
            "未配置 LLM api_key（设 ANTHROPIC_API_KEY 或 OPENAI_API_KEY/DEEPSEEK_API_KEY）"
        )
    if protocol == "anthropic":
        return await _call_anthropic(messages, key, base, model, max_tokens)
    return await _call_openai(
        messages, key, base, model, max_tokens,
        temperature if temperature is not None else 0.3,
    )
