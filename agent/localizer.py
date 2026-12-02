"""
localizer — 定位阶段的有界自主探索子循环（「阶段级 workflow、步骤级 agent」）
==============================================================================

背景 reademe/升级可行性_repo定位与自主循环.md §4.2 第 3 条：外层编排不动，只在
「定位」这一步给模型一个有界自主循环——max_steps 预算内模型自己决定调哪个
RepoTools 检索工具、看回灌的 observation 再继续，直到显式 submit(files+lines)。

与 sub_agent.py 刻意不同（新文件、不 import 不修改它）：
1. 记忆策略：sub_agent 的 memory[-6:] 窗口会丢早期 grep 证据。本文件完整保留
   每轮 (thought, action, observation) 三元组（observation=工具返回 dict 的
   content 字段，工具层已截到 ≤2000 字符）；总历史超 _SUMMARY_THRESHOLD(30) 轮
   才做滚动摘要——最早一半压成一段文字（纯字符串拼接，不额外调 LLM，别过度设计）。
2. 协议：文本 JSON，每轮只输出一个对象（先例 sub_agent.py:334-348，仅参考格式）。
   F4 叮嘱已落实：只把返回 dict 的 content 喂进上下文，绝不 json.dumps 整个 dict
   （命中明细在 meta 里，是给程序消费的，塞不进 content 预算）。
3. 判停三态：submit → submitted；预算耗尽 → 取轨迹里最后一次提到的文件当答案，
   budget_exhausted；连续 3 轮畸形 JSON（每轮先追加纠正消息重试）→ error。

LLM：走 agent.llm_client.llm_complete（环境 ANTHROPIC_* 优先）。循环内强制关
thinking——llm_client.py:115 读 ANTHROPIC_DISABLE_THINKING 开关，这里用上下文
管理器临时置 1、退出恢复原值（不污染进程全局，spike 脚本对比开/关时互不干扰）。
llm 参数可注入：async callable，收 OpenAI 格式 messages 列表、返回 assistant
文本；离线测试用 stub 顶替，零 API。

网络纪律：单次调用异常（429/限流/超时）→ 退避 30-60s 重试 ≤3 次；仍失败记
env_error 并返回 status=error 的结构化结果，不抛不中止上层。
"""
from __future__ import annotations

import asyncio
import inspect
import json
import os
import random
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from agent.repo_tools import RepoTools, TOOLS

# ── 常量 ──────────────────────────────────────────────────────
_SUMMARY_THRESHOLD = 30          # 总历史超过这个轮数才滚动摘要（压最早一半）
_MALFORMED_LIMIT = 3             # 连续畸形 JSON 上限，达到 → status=error
_LLM_RETRIES = 3                 # 单次 LLM 调用异常的重试次数（429/超时）
_BACKOFF_RANGE = (30.0, 60.0)    # 重试退避秒数区间（可用 retry_backoff 覆盖，测试用）
_MAX_TOKENS = 2000               # llm_complete 输出预算（Anthropic 路径自会抬到 4096）
_RAW_ECHO_CAP = 4000             # 回显模型原始输出进上下文时的单条上限

# 可注入 LLM：async (messages) -> str
LLMFn = Callable[[List[Dict[str, str]]], Awaitable[str]]

# budget_exhausted 兜底提取用的「像文件路径」正则（常见源码/配置扩展名）
_FILE_RX = re.compile(
    r"[A-Za-z0-9_\-./\\]+\.(?:java|kt|scala|groovy|py|js|jsx|ts|tsx|c|h|cc|cpp|hpp|"
    r"cs|go|rs|rb|php|xml|json|ya?ml|properties|gradle|md|txt|sh|sql)"
)


# ── thinking 开关 ─────────────────────────────────────────────

@contextmanager
def _thinking_off():
    """循环内强制关 thinking：临时设 ANTHROPIC_DISABLE_THINKING=1，退出恢复。

    llm_client.py:111-116 只在发请求时读这个环境变量，所以置位→调用→恢复
    即可，不影响进程里其他组件（也不影响 spike 脚本的 thinking-on 对比组）。
    """
    key = "ANTHROPIC_DISABLE_THINKING"
    prev = os.environ.get(key)
    os.environ[key] = "1"
    try:
        yield
    finally:
        if prev is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = prev


async def _default_llm(messages: List[Dict[str, str]]) -> str:
    """默认 LLM：llm_complete + 强制关 thinking。"""
    from agent.llm_client import llm_complete
    with _thinking_off():
        return await llm_complete(messages, max_tokens=_MAX_TOKENS)


# ── system prompt（工具清单从 RepoTools 签名+docstring 生成，单一事实来源） ──

def _tool_manual() -> str:
    """把 RepoTools 五件套渲染成 prompt 里的工具说明。"""
    lines = []
    for name in TOOLS:
        fn = getattr(RepoTools, name)
        params = []
        for pname, p in inspect.signature(fn).parameters.items():
            if pname == "self":
                continue
            if p.default is inspect.Parameter.empty:
                params.append(pname)
            else:
                params.append(f"{pname}={p.default!r}")
        doc = " ".join((fn.__doc__ or "").split())   # 压平多行 docstring
        lines.append(f"- {name}({', '.join(params)})：{doc}")
    return "\n".join(lines)


def _build_system_prompt(max_steps: int) -> str:
    return f"""你是代码仓库 bug 定位专家。给你一份缺陷报告（issue），你要在这个仓库里找出最可能包含 bug 的文件和行号范围。

## 工作方式
你有至多 {max_steps} 步工具调用预算。每一轮只输出一个 JSON 对象，二选一：

1. 调用工具继续探索：
{{"thought": "对当前证据的分析与下一步意图", "action": {{"tool": "工具名", "args": {{"参数名": 参数值}}}}}}

2. 提交最终答案（有把握时尽快提交，别耗尽预算）：
{{"thought": "为什么是这些文件/行", "submit": {{"files": ["相对/路径/File.java"], "lines": [[起始行, 结束行]], "evidence": "定位证据摘要"}}}}

只输出这一个 JSON 对象。不要输出任何其他文本、markdown 代码围栏或注释。

## 可用工具（每轮工具执行后，你会收到一条 [observation] 消息 = 工具返回的 content 文本，可能带 ...[TRUNCATED]）
{_tool_manual()}

注意：工具返回里提到的 meta/hits 等结构化字段你看不到，content 就是全部观察；grep 的 content 是 "文件:行号: 内容" 预览。
仓库是代码快照：没有 git 历史，也没有 shell/git 类工具——只有上面五个检索工具，别把预算浪费在不存在的工具上。

## 建议策略
- 先 repo_tree 看整体布局；从题面提取类名/方法名/关键数值/报错词去 grep_search；
- 全限定类名转路径用 glob_search（如 org.foo.Bar → 模式 *org/foo/Bar.java）；
- read_file 确认候选方法体，lines 给出可疑方法的行区间（可多段）；
- 同一查询不要重复做；观察到的证据相互印证后即 submit。"""


# ── JSON 解析与校验（宽容解析：剥围栏、掐头去尾取首个 { 到末个 }） ──

def _parse_json(text: str) -> Optional[Dict[str, Any]]:
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t)
    start, end = t.find("{"), t.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        obj = json.loads(t[start:end + 1])
    except Exception:
        return None
    return obj if isinstance(obj, dict) else None


def _validate(obj: Dict[str, Any]) -> Tuple[Optional[str], str]:
    """结构校验。返回 (kind, reason)：kind ∈ {'action','submit',None}。"""
    if "submit" in obj:
        s = obj["submit"]
        if not isinstance(s, dict) or not isinstance(s.get("files"), list):
            return None, "submit 需要 files 列表"
        return "submit", ""
    if "action" in obj:
        a = obj["action"]
        if not isinstance(a, dict) or not isinstance(a.get("tool"), str) or not a["tool"].strip():
            return None, "action 需要 tool 名"
        if a.get("args") is not None and not isinstance(a["args"], dict):
            return None, "action.args 必须是对象"
        return "action", ""
    return None, "缺少 action 或 submit 字段"


def _norm_submit(s: Dict[str, Any]) -> Dict[str, Any]:
    """归一化 submit：files → 相对 posix 路径列表；lines → [[a,b]] 整数对。"""
    files = []
    for f in s.get("files") or []:
        if isinstance(f, str) and f.strip():
            files.append(f.strip().replace("\\", "/").lstrip("/"))
    lines = []
    for ln in s.get("lines") or []:
        if isinstance(ln, (list, tuple)) and len(ln) == 2:
            try:
                a, b = int(ln[0]), int(ln[1])
            except (TypeError, ValueError):
                continue
            lines.append([min(a, b), max(a, b)])
    return {"files": files, "lines": lines, "evidence": str(s.get("evidence", ""))}


# ── budget_exhausted 兜底：轨迹里最后一次提到的文件 ──

def _last_file_in(text: str) -> Optional[str]:
    if not isinstance(text, str) or not text:
        return None
    last = None
    for m in _FILE_RX.finditer(text):
        last = m.group(0)
    if last is None:
        return None
    return last.replace("\\", "/").lstrip("/")


def _last_mentioned_file(history: List[Dict[str, Any]]) -> Optional[str]:
    """倒序扫轨迹：每轮先看 thought（模型自己的话），再看 action 参数，最后看 observation。"""
    for h in reversed(history):
        texts = [h.get("thought") or ""]
        args = (h.get("action") or {}).get("args") or {}
        texts += [v for v in args.values() if isinstance(v, str)]
        texts.append(h.get("observation") or "")
        for t in texts:
            got = _last_file_in(t)
            if got:
                return got
    return None


# ── 紧凑轨迹（F7 接口级增补：评测报告要复盘「先看了什么/怎么缩小/为什么提交」） ──

def _compact_trajectory(history: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """把 history 压成可 JSON 序列化的紧凑轨迹，每个有效轮一条。

    只加返回键、不改循环行为：observation 只留头 160 字符、args/thought 截断，
    避免评测 JSON 膨胀（完整 observation 仍在循环上下文里，不受影响）。
    """
    traj: List[Dict[str, Any]] = []
    for i, h in enumerate(history, 1):
        act = h.get("action")
        if act:
            traj.append({
                "step": i, "kind": "action", "tool": act.get("tool"),
                "args": json.dumps(act.get("args") or {}, ensure_ascii=False)[:160],
                "thought": (h.get("thought") or "")[:200],
                "obs_head": (h.get("observation") or "")[:160],
            })
        else:
            s = h.get("submit") or {}
            traj.append({
                "step": i, "kind": "submit",
                "files": s.get("files"), "lines": s.get("lines"),
                "thought": (h.get("thought") or "")[:200],
                "evidence": str(s.get("evidence") or "")[:200],
            })
    return traj


# ── 滚动摘要（>30 轮才触发；把最早一半压成一段文字，纯拼接零 LLM） ──

def _compress(entries: List[Dict[str, Any]]) -> str:
    parts = []
    for h in entries:
        act = h.get("action")
        if act:
            a = f"{act['tool']}({json.dumps(act.get('args') or {}, ensure_ascii=False)[:120]})"
        else:
            a = "(无动作)"
        obs = (h.get("observation") or "").replace("\n", " ")[:200]
        parts.append(f"- 想: {(h.get('thought') or '')[:150]} | 做: {a} | 见: {obs}")
    return "\n".join(parts)


# ── 上下文组装（每轮重建，保证摘要/纠正消息一致性） ──

def _build_context(system: str, issue_text: str, max_steps: int,
                   summary: Optional[str], history: List[Dict[str, Any]],
                   correction: Optional[Tuple[str, str]]) -> List[Dict[str, str]]:
    msgs: List[Dict[str, str]] = [{"role": "system", "content": system}]
    intro = f"缺陷报告：\n{issue_text}"
    if summary:
        intro += f"\n\n[早期探索摘要（已压缩的前几轮）]\n{summary}"
    intro += f"\n\n请开始定位。每轮只输出一个 JSON 对象（action 或 submit）。预算 {max_steps} 步。"
    msgs.append({"role": "user", "content": intro})
    for h in history:
        msgs.append({"role": "assistant", "content": h["raw"]})
        if h.get("observation") is not None:
            tool = (h.get("action") or {}).get("tool", "?")
            msgs.append({"role": "user", "content": f"[observation:{tool}]\n{h['observation']}"})
    if correction:
        msgs.append({"role": "assistant", "content": correction[0]})
        msgs.append({"role": "user", "content": correction[1]})
    return msgs


# 冒烟实测：模型看不到剩余预算，难题上会一直探索到耗尽（budget_exhausted 兜底
# 只能取「最后提到的文件」，噪音大）。剩 2 步时在 observation 尾部提醒收敛。
_LOW_BUDGET_HINT = (
    "\n\n[系统提示] 工具预算只剩 2 步。若还无法完全确认，请基于现有证据 submit "
    "当前最优猜测（files 给最可能的 1-3 个文件，lines 可给粗范围）——"
    "带证据的 submit 比耗尽预算更有价值。"
)

# 3 次真冒烟实测：软提示不足以让 qwen（关 thinking）在难题上收手，
# 最后一轮升级为硬性指令（仍留 budget_exhausted 兜底防不听话）。
_LAST_STEP_HINT = (
    "\n\n[系统指令] 预算只剩最后 1 步，下一轮是最后一轮。下一轮必须输出 submit："
    "files 填你认为最可能的 1-3 个文件（相对路径），lines 可给粗略范围，"
    "evidence 写明把握程度。禁止再输出 action。"
)

_CORRECTION_TEXT = (
    "你上一轮输出不是约定的合法 JSON。请只输出一个合法 JSON 对象："
    '{"thought": "...", "action": {"tool": "...", "args": {...}}} 或 '
    '{"thought": "...", "submit": {"files": [...], "lines": [[起, 止]], "evidence": "..."}}。'
    "不要输出任何其他文本或代码围栏。"
)


# ── 主入口 ──

async def localize(
    repo_dir: str | Path,
    issue_text: str,
    max_steps: int = 12,
    llm: Optional[LLMFn] = None,
    *,
    retry_backoff: Optional[Tuple[float, float]] = _BACKOFF_RANGE,
) -> Dict[str, Any]:
    """在 repo_dir 上自主探索定位 issue_text 描述的 bug。

    Args:
        repo_dir: 仓库根目录（RepoTools 的 root jail）。
        issue_text: 题面（缺陷报告文本）。
        max_steps: 工具调用预算（成功解析出 action/submit 的轮数才计步）。
        llm: 可注入的 async callable(messages)->str；None 用 llm_complete（关 thinking）。
        retry_backoff: LLM 调用异常时的退避秒数区间（默认 30-60s；测试可传 (0,0)）。

    Returns:
        {"files": [相对路径...], "lines": [[start, end]...], "steps": int,
         "thought_history": [str...], "status": "submitted"|"budget_exhausted"|"error",
         "trajectory": [紧凑轨迹条目...],
         可选: "evidence"/"error"/"env_error"}
    """
    llm = llm or _default_llm
    backoff = retry_backoff if retry_backoff is not None else _BACKOFF_RANGE
    root = Path(repo_dir)
    if not root.is_dir():
        return {"files": [], "lines": [], "steps": 0, "thought_history": [],
                "status": "error", "trajectory": [],
                "error": f"repo_dir 不存在或不是目录: {repo_dir}"}

    tools = RepoTools(root)
    system = _build_system_prompt(max_steps)
    history: List[Dict[str, Any]] = []   # 每项 {thought, action, observation, raw}
    thoughts: List[str] = []
    summary: Optional[str] = None
    correction: Optional[Tuple[str, str]] = None   # (畸形原文, 纠正消息)
    malformed_streak = 0
    steps = 0
    env_errors: List[str] = []

    async def _call(msgs: List[Dict[str, str]]) -> Optional[str]:
        """带退避重试的 LLM 调用；重试耗尽返回 None（记 env_error，不抛）。"""
        last_err: Optional[Exception] = None
        for attempt in range(_LLM_RETRIES + 1):
            try:
                return await llm(msgs)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                last_err = e
                if attempt < _LLM_RETRIES:
                    await asyncio.sleep(random.uniform(*backoff))
        env_errors.append(f"{type(last_err).__name__}: {last_err}")
        return None

    while steps < max_steps:
        msgs = _build_context(system, issue_text, max_steps, summary, history, correction)
        raw = await _call(msgs)
        if raw is None:                       # 网络/限流重试耗尽 → env_error 收场
            return {"files": [], "lines": [], "steps": steps,
                    "thought_history": thoughts, "status": "error",
                    "trajectory": _compact_trajectory(history),
                    "env_error": "; ".join(env_errors)}

        obj = _parse_json(raw)
        kind = None
        reason = "无法解析出 JSON 对象"
        if obj is not None:
            kind, reason = _validate(obj)

        if kind is None:                      # 畸形：纠正消息重试，连续 3 次 → error
            malformed_streak += 1
            if malformed_streak >= _MALFORMED_LIMIT:
                return {"files": [], "lines": [], "steps": steps,
                        "thought_history": thoughts, "status": "error",
                        "trajectory": _compact_trajectory(history),
                        "error": f"连续 {_MALFORMED_LIMIT} 轮畸形 JSON（最后原因: {reason}）"}
            correction = (raw[:_RAW_ECHO_CAP], _CORRECTION_TEXT)
            continue
        malformed_streak = 0
        correction = None

        thought = str(obj.get("thought", ""))
        thoughts.append(thought)
        raw_echo = (raw or "")[:_RAW_ECHO_CAP]

        if kind == "submit":
            payload = _norm_submit(obj["submit"])
            history.append({"thought": thought, "action": None,
                            "observation": None, "raw": raw_echo,
                            "submit": payload})
            return {"files": payload["files"], "lines": payload["lines"],
                    "steps": steps + 1, "thought_history": thoughts,
                    "status": "submitted", "evidence": payload["evidence"],
                    "trajectory": _compact_trajectory(history)}

        # action：执行工具 → 只回灌 content（或 error 文案），永不 dumps 整个 dict
        tool = obj["action"]["tool"].strip()
        args = obj["action"].get("args") or {}
        result = tools.dispatch(tool, args)
        if result.get("ok"):
            obs = result.get("content") or "[工具返回空内容]"
        else:
            obs = f"[工具错误] {result.get('error', '未知错误')}"
        history.append({"thought": thought, "action": {"tool": tool, "args": args},
                        "observation": obs, "raw": raw_echo})
        steps += 1
        left = max_steps - steps
        if left == 2:                         # 还剩两轮：软提醒收敛
            history[-1]["observation"] += _LOW_BUDGET_HINT
        elif left == 1:                       # 下一轮是最后一轮：硬性要求 submit
            history[-1]["observation"] += _LAST_STEP_HINT

        if len(history) > _SUMMARY_THRESHOLD:   # 滚动摘要：压最早一半
            cut = len(history) // 2
            block = _compress(history[:cut])
            summary = f"{summary}\n{block}" if summary else block
            history = history[cut:]

    # 预算耗尽：取轨迹里最后一次提到的文件当答案
    last_file = _last_mentioned_file(history)
    return {"files": [last_file] if last_file else [], "lines": [],
            "steps": steps, "thought_history": thoughts,
            "status": "budget_exhausted",
            "trajectory": _compact_trajectory(history)}
