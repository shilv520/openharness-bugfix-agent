#!/usr/bin/env python
"""
spike_tool_calling.py — qwen3.8-max 在 ANTHROPIC_BASE_URL 端点上「原生 tools 参数」可用性 spike
================================================================================================

背景：reademe/升级可行性_repo定位与自主循环.md §4.2 第 3 条——文本 JSON 协议是主路线
（agent/localizer.py 已交付），本 spike 只回答一个问题：这个端点认不认 Anthropic 原生
tools/tool_use/tool_result 协议？认 → 未来可升级原生 function-calling（go）；不认 →
文本协议是唯一路线（no-go）。spike 结果不阻塞 localizer。

llm_client.py 没有 tools 路径（也不改它），这里用 aiohttp 手搓 /v1/messages 请求。

2×2 对比（共 ≤18 次调用）：
  thinking 开/关 ×
    A. 单轮给 3 个工具定义，看是否吐 tool_use 块（每格 3 次）
    B. 3 轮 tool_result 往返（tool_use_id 配对；thinking 开时原样回显 thinking 块，
       这是 Anthropic 协议对多轮 tool-use 的硬性要求）（每格 2 段对话 × 3 轮）

纪律：
  - .env 只读 ANTHROPIC_BASE_URL/API_KEY/MODEL；key 永不打印（只打 [set len=NN]）。
  - 429/5xx/超时：退避 30-60s 重试 ≤3 次，仍失败记 env_error 继续下一格，不中止。
  - 只打印：HTTP 状态码、stop_reason、content block 类型序列、tool_use 的 name/input。
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import aiohttp

_project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_project_root))

from dotenv import load_dotenv
load_dotenv(_project_root / ".env", override=True)

BASE = (os.environ.get("ANTHROPIC_BASE_URL") or "").rstrip("/")
KEY = os.environ.get("ANTHROPIC_API_KEY") or ""
MODEL = os.environ.get("ANTHROPIC_MODEL") or "qwen3.8-max"
URL = f"{BASE}/v1/messages"
VERSION = "2023-06-01"
TIMEOUT = aiohttp.ClientTimeout(total=180)      # thinking-on 单次可达 150s
RETRIES = 3
BACKOFF = (30.0, 60.0)

# ── 3 个探针工具（Anthropic tools 格式） ──────────────────────
TOOLS = [
    {
        "name": "get_weather",
        "description": "查询指定城市的当前天气（模拟数据源）。",
        "input_schema": {
            "type": "object",
            "properties": {"city": {"type": "string", "description": "城市名，如 北京"}},
            "required": ["city"],
        },
    },
    {
        "name": "add",
        "description": "计算两个数字之和。",
        "input_schema": {
            "type": "object",
            "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
            "required": ["a", "b"],
        },
    },
    {
        "name": "reverse_text",
        "description": "把一段文本反转后返回。",
        "input_schema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    },
]

_IMPL = {
    "get_weather": lambda i: f"{i.get('city', '?')}：晴，25°C，微风（模拟数据）",
    "add": lambda i: str((i.get("a") or 0) + (i.get("b") or 0)),
    "reverse_text": lambda i: str(i.get("text", ""))[::-1],
}

PROMPT = "北京现在天气怎么样？另外帮我算 3 加 4 等于几？两件事都必须调用工具完成，不要自己编答案。"
SYSTEM = "你是一个工具测试助手。需要外部信息或计算时必须调用提供的工具。"


def mask_key(k: str) -> str:
    """key 只报存在性和长度，永不回显内容。"""
    return f"[set len={len(k)}]" if k else "[MISSING]"


def block_types(data: Dict[str, Any]) -> List[str]:
    """报文形状 = content block 类型序列（这是本 spike 的核心观测值）。"""
    return [b.get("type", "?") for b in (data.get("content") or []) if isinstance(b, dict)]


async def post(session: aiohttp.ClientSession, payload: Dict[str, Any],
               tag: str) -> Tuple[int, Dict[str, Any], float]:
    """带退避重试的裸 POST。返回 (status, data|{env_error/raw}, elapsed_s)。"""
    headers = {"x-api-key": KEY, "anthropic-version": VERSION,
               "content-type": "application/json"}
    last: Optional[str] = None
    for attempt in range(RETRIES + 1):
        t0 = time.time()
        try:
            async with session.post(URL, headers=headers, json=payload,
                                    timeout=TIMEOUT) as resp:
                raw = await resp.text()
                dt = time.time() - t0
                if resp.status == 200:
                    try:
                        return 200, json.loads(raw), dt
                    except Exception as e:
                        return 200, {"env_error": f"non-JSON body: {e}",
                                     "raw": raw[:300]}, dt
                body_snip = raw[:300]
                if resp.status in (429, 500, 502, 503, 529) and attempt < RETRIES:
                    wait = random.uniform(*BACKOFF)
                    print(f"  [{tag}] HTTP {resp.status}，退避 {wait:.0f}s 重试 "
                          f"{attempt + 1}/{RETRIES}", flush=True)
                    await asyncio.sleep(wait)
                    continue
                return resp.status, {"raw": body_snip}, dt
        except asyncio.CancelledError:
            raise
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
            if attempt < RETRIES:
                wait = random.uniform(*BACKOFF)
                print(f"  [{tag}] {last}，退避 {wait:.0f}s 重试 "
                      f"{attempt + 1}/{RETRIES}", flush=True)
                await asyncio.sleep(wait)
                continue
    return -1, {"env_error": last or "unknown"}, 0.0


def make_payload(messages: List[Dict[str, Any]], thinking_on: bool) -> Dict[str, Any]:
    p: Dict[str, Any] = {
        "model": MODEL,
        "max_tokens": 8192 if thinking_on else 4096,   # thinking 也计入 max_tokens
        "system": SYSTEM,
        "messages": messages,
        "tools": TOOLS,
        "tool_choice": {"type": "auto"},
    }
    if not thinking_on:
        p["thinking"] = {"type": "disabled"}           # 与 llm_client.py:116 同款开关
    # thinking-on 组不发 thinking 参数 = 端点默认行为（llm_client 注释实测：默认吐 thinking）
    return p


def report(tag: str, status: int, data: Dict[str, Any], dt: float) -> bool:
    """打印一次调用的观测值，返回是否出现 tool_use 块。"""
    types = block_types(data)
    stop = data.get("stop_reason")
    has_tu = "tool_use" in types
    extra = ""
    if status != 200:
        extra = f" body={json.dumps(data, ensure_ascii=False)[:260]}"
    err = data.get("usage", {}).get("output_tokens") if status == 200 else None
    print(f"  [{tag}] HTTP {status} | blocks={types} | stop={stop} | "
          f"out_tok={err} | {dt:.1f}s{extra}", flush=True)
    for b in data.get("content") or []:
        if isinstance(b, dict) and b.get("type") == "tool_use":
            print(f"      tool_use: name={b.get('name')} id={str(b.get('id'))[:28]} "
                  f"input={json.dumps(b.get('input'), ensure_ascii=False)[:120]}", flush=True)
    return has_tu


async def cell_single(session: aiohttp.ClientSession, thinking_on: bool,
                      n: int, stats: Dict[str, Any]) -> None:
    """格子 A：单轮 + 3 工具定义，看是否吐 tool_use。"""
    label = "on " if thinking_on else "off"
    print(f"\n== A[{label}] 单轮 tool_use 探针 ×{n} ==", flush=True)
    tu = ok = 0
    durs: List[float] = []
    for i in range(n):
        status, data, dt = await post(
            session, make_payload([{"role": "user", "content": PROMPT}], thinking_on),
            f"A-{label}#{i + 1}")
        durs.append(dt)
        if status == 200:
            ok += 1
            if report(f"A-{label}#{i + 1}", status, data, dt):
                tu += 1
        else:
            report(f"A-{label}#{i + 1}", status, data, dt)
    stats[f"A_{label.strip()}"] = {"http200": ok, "tool_use": tu, "n": n,
                                   "avg_s": round(sum(durs) / len(durs), 1) if durs else None}


async def cell_roundtrip(session: aiohttp.ClientSession, thinking_on: bool,
                         conv_id: str, stats: Dict[str, Any]) -> None:
    """格子 B 的单段对话：至多 3 轮 tool_use ↔ tool_result 往返（id 配对）。"""
    label = "on " if thinking_on else "off"
    msgs: List[Dict[str, Any]] = [{"role": "user", "content": PROMPT}]
    rounds_done = pairs = 0
    durs: List[float] = []
    for rnd in range(1, 4):
        tag = f"B-{label}-{conv_id}.r{rnd}"
        status, data, dt = await post(session, make_payload(msgs, thinking_on), tag)
        durs.append(dt)
        if status != 200:
            report(tag, status, data, dt)
            print(f"  [{tag}] 非 200，本段对话提前结束", flush=True)
            break
        types = block_types(data)
        tool_uses = [b for b in (data.get("content") or [])
                     if isinstance(b, dict) and b.get("type") == "tool_use"]
        print(f"  [{tag}] HTTP 200 | blocks={types} | stop={data.get('stop_reason')} | "
              f"{dt:.1f}s | tool_use×{len(tool_uses)}", flush=True)
        rounds_done = rnd
        if not tool_uses:
            # 没有 tool_use：若已有文本收尾也算协议可用（模型选择不再调工具）
            txt = "".join(b.get("text", "") for b in data.get("content") or []
                          if isinstance(b, dict) and b.get("type") == "text")
            print(f"      无 tool_use，text 收尾: {txt[:120]!r}", flush=True)
            break
        # Anthropic 多轮 tool-use：assistant 轮必须原样回显（含 thinking 块），
        # 下一条 user 消息用 tool_result + tool_use_id 配对
        msgs.append({"role": "assistant", "content": data.get("content")})
        results = []
        for b in tool_uses:
            name = b.get("name", "")
            out = _IMPL.get(name, lambda i: f"unknown tool {name!r}")(b.get("input") or {})
            results.append({"type": "tool_result", "tool_use_id": b.get("id"),
                            "content": out})
            print(f"      -> tool_result(id={str(b.get('id'))[:20]}…) = {out[:60]!r}",
                  flush=True)
            pairs += 1
        msgs.append({"role": "user", "content": results})
    key = f"B_{label.strip()}"
    s = stats.setdefault(key, {"convs": 0, "rounds_done": 0, "pairs": 0, "durs": []})
    s["convs"] += 1
    s["rounds_done"] += rounds_done
    s["pairs"] += pairs
    s["durs"] += durs


async def main() -> None:
    print(f"endpoint: {BASE or '[MISSING]'} | model: {MODEL} | key: {mask_key(KEY)}")
    if not BASE or not KEY:
        print("缺 ANTHROPIC_BASE_URL/API_KEY，无法 spike。")
        return
    stats: Dict[str, Any] = {}
    t_all = time.time()
    async with aiohttp.ClientSession() as session:
        # thinking OFF 组（秒级，先跑）
        await cell_single(session, False, 3, stats)
        for cid in ("c1", "c2"):
            print(f"\n== B[off] tool_result 往返对话 {cid}（3 轮） ==", flush=True)
            await cell_roundtrip(session, False, cid, stats)
        # thinking ON 组（60-150s/次，后跑）
        await cell_single(session, True, 3, stats)
        for cid in ("c1", "c2"):
            print(f"\n== B[on ] tool_result 往返对话 {cid}（3 轮） ==", flush=True)
            await cell_roundtrip(session, True, cid, stats)

    print(f"\n===== 汇总（总耗时 {time.time() - t_all:.0f}s） =====")
    for k, v in stats.items():
        if k.startswith("B_") and "durs" in v:
            durs = v.pop("durs")
            v["avg_call_s"] = round(sum(durs) / len(durs), 1) if durs else None
            v["calls"] = len(durs)
        print(f"  {k}: {json.dumps(v, ensure_ascii=False)}")
    a_off = stats.get("A_off", {})
    a_on = stats.get("A_on", {})
    b_off = stats.get("B_off", {})
    b_on = stats.get("B_on", {})
    go_off = a_off.get("tool_use", 0) > 0 and b_off.get("pairs", 0) > 0
    go_on = a_on.get("tool_use", 0) > 0 and b_on.get("pairs", 0) > 0
    print(f"\n判定参考：thinking-off 原生 tools {'可用' if go_off else '不可用'} | "
          f"thinking-on {'可用' if go_on else '不可用'}")
    print("（最终 go/no-go 结论由任务报告给出；本 spike 不影响 localizer 文本协议主路线）")


if __name__ == "__main__":
    asyncio.run(main())
