#!/usr/bin/env python
"""
test_localizer.py — agent/localizer.py 的离线测试（stub LLM，零 API）
=====================================================================

跑法：python scripts/test_localizer.py   （在项目根目录；退出码 0=全过）

覆盖路径（全部在 tempfile mini java 树上）：
1. 正常 submit 路径（repo_tree → grep → read_file → submit，判分字段逐一断言）
2. budget_exhausted 路径（只 action 不 submit，兜底取轨迹最后提到的文件）
3. 畸形 JSON：纠正重试后恢复 + 连续 3 轮畸形 → status=error
4. 工具异常回灌：dispatch 返回 ok:false（not found / 路径穿越 / 未知工具）时
   循环不崩，且 [工具错误] 文案确实喂回了模型上下文
5. 滚动摘要：>30 轮触发，早期 thought 进摘要且消息数被压缩
6. 预算告急提醒：剩 2 步时收敛提示注入 observation 且只注入一次
7. LLM 网络异常：重试 ≤3 次后记 env_error 返回 error（backoff=(0,0) 不真等）

Stub 按脚本吐预置 JSON 序列，并记录每轮收到的完整 messages 供断言。
"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from typing import Dict, List

_project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_project_root))

from agent.localizer import localize    # noqa: E402  （触发 agent/__init__ 的 INFO 日志，既有行为）

FAST = {"retry_backoff": (0.0, 0.0)}    # 测试不真等 30-60s 退避

FOO = "src/main/java/com/example/Foo.java"
BAR = "src/main/java/com/example/util/Bar.java"


# ── mini java 树 ──────────────────────────────────────────────

def build_mini_repo(root: str) -> Path:
    repo = Path(root) / "mini-repo"
    (repo / "src/main/java/com/example/util").mkdir(parents=True)
    (repo / "src/test/java/com/example").mkdir(parents=True)
    (repo / "pom.xml").write_text(
        "<project><artifactId>mini</artifactId></project>\n", encoding="utf-8")
    (repo / FOO).write_text(
        "package com.example;\n\npublic class Foo {\n\n"
        "    // BUG: 负数金额四舍五入方向错了\n"
        "    public double computeTax(double income) {\n"
        "        double rate = 0.15;\n"
        "        if (income < 0) {\n"
        "            return income * rate;\n"
        "        }\n"
        "        return Math.round(income * rate);\n"
        "    }\n}\n", encoding="utf-8")
    (repo / "src/main/java/com/example/util/Bar.java").write_text(
        "package com.example.util;\n\npublic class Bar {\n"
        "    public int helper() { return 42; }\n}\n", encoding="utf-8")
    (repo / "src/test/java/com/example/FooTest.java").write_text(
        "package com.example;\n\npublic class FooTest {\n"
        "    public void testComputeTax() { }\n}\n", encoding="utf-8")
    return repo


# ── stub LLM ─────────────────────────────────────────────────

class ScriptedLLM:
    """按预置序列吐响应；记录每轮收到的 messages。序列耗尽则吐保底 submit。"""

    def __init__(self, responses: List[str]):
        self.responses = list(responses)
        self.calls: List[List[Dict[str, str]]] = []

    async def __call__(self, messages: List[Dict[str, str]]) -> str:
        self.calls.append([dict(m) for m in messages])
        if not self.responses:
            return ('{"thought":"stub 序列耗尽","submit":{"files":[],'
                    '"lines":[],"evidence":"stub exhausted"}}')
        return self.responses.pop(0)


class RaisingLLM:
    """每次都抛（模拟 429/超时），验证退避重试后 env_error 收场。"""

    def __init__(self):
        self.n = 0

    async def __call__(self, messages: List[Dict[str, str]]) -> str:
        self.n += 1
        raise RuntimeError("429 too many requests (simulated)")


def act(thought: str, tool: str, args: dict) -> str:
    return json.dumps({"thought": thought, "action": {"tool": tool, "args": args}},
                      ensure_ascii=False)


def submit(thought: str, files: list, lines: list, evidence: str = "e") -> str:
    return json.dumps({"thought": thought,
                       "submit": {"files": files, "lines": lines, "evidence": evidence}},
                      ensure_ascii=False)


def user_msgs(calls: List[List[Dict[str, str]]], idx: int) -> List[str]:
    """第 idx 轮调用里所有 user 消息的 content。"""
    return [m["content"] for m in calls[idx] if m["role"] == "user"]


ISSUE = ("--- failing test (redacted)\n"
         "junit.framework.AssertionFailedError: expected:<0.0> but was:<-12.75>\n"
         "疑似 com.example.Foo 的 computeTax 对负数处理有误。")


# ── 用例 ─────────────────────────────────────────────────────

def test_submit_path(repo: Path):
    """正常路径：tree → grep → read → submit，字段逐一断言 + 只回灌 content。"""
    stub = ScriptedLLM([
        act("先看布局", "repo_tree", {"max_depth": 6}),
        act("搜方法名", "grep_search", {"pattern": "computeTax"}),
        act("读候选文件", "read_file", {"rel_path": FOO}),
        submit("computeTax 负数分支返回未取整值", [FOO], [[6, 12]], "负数分支少了 abs/round"),
    ])
    r = asyncio.run(localize(repo, ISSUE, max_steps=12, llm=stub, **FAST))

    assert r["status"] == "submitted", r
    assert r["files"] == [FOO], r["files"]
    assert r["lines"] == [[6, 12]], r["lines"]
    assert r["steps"] == 4, r["steps"]
    assert len(r["thought_history"]) == 4 and r["thought_history"][0] == "先看布局"
    assert r["evidence"] == "负数分支少了 abs/round"
    assert len(stub.calls) == 4

    # 第 2 轮上下文里应出现 repo_tree 的真实 content（树里有 Foo.java）
    obs1 = user_msgs(stub.calls, 1)
    assert any("[observation:repo_tree]" in m and "Foo.java" in m for m in obs1), obs1
    # 第 3 轮应出现 grep 的 "文件:行号: 内容" 预览
    obs2 = user_msgs(stub.calls, 2)
    assert any("[observation:grep_search]" in m and "computeTax" in m for m in obs2), obs2
    # 第 4 轮应出现 read_file 的文件内容
    obs3 = user_msgs(stub.calls, 3)
    assert any("package com.example;" in m for m in obs3), obs3
    # F4 叮嘱：整个返回 dict（ok/meta/truncated 键）绝不进上下文
    for call in stub.calls:
        for m in call:
            assert '{"ok"' not in m["content"] and "'meta'" not in m["content"], m["content"][:200]


def test_budget_exhausted(repo: Path):
    """只 action 不 submit → budget_exhausted，兜底取轨迹最后提到的文件。"""
    stub = ScriptedLLM([
        act("看布局", "repo_tree", {"max_depth": 4}),
        act("读 Foo", "read_file", {"rel_path": FOO}),
        act("再读 Bar", "read_file", {"rel_path": BAR}),
    ])
    r = asyncio.run(localize(repo, ISSUE, max_steps=3, llm=stub, **FAST))

    assert r["status"] == "budget_exhausted", r
    assert r["steps"] == 3, r["steps"]
    assert r["files"] == [BAR], r["files"]      # 最后一次提到的文件
    assert r["lines"] == []
    assert len(r["thought_history"]) == 3
    assert len(stub.calls) == 3                  # 预算耗尽不再多问一轮


def test_malformed_then_recover(repo: Path):
    """畸形 JSON → 追加纠正消息重试 → 恢复；畸形轮不计步。"""
    stub = ScriptedLLM([
        "好的！我先来看一下代码结构。",                       # 畸形：纯文本
        act("列根目录", "list_dir", {"rel_path": "."}),       # 纠正后恢复
        submit("就它了", [FOO], [[6, 12]]),
    ])
    r = asyncio.run(localize(repo, ISSUE, max_steps=12, llm=stub, **FAST))

    assert r["status"] == "submitted", r
    assert r["steps"] == 2, r["steps"]                         # 畸形轮不计步
    assert len(stub.calls) == 3
    # 第 2 轮调用里：畸形原文被回显 + 纠正消息紧随其后
    msgs = stub.calls[1]
    assert msgs[-2]["role"] == "assistant" and "先来看一下代码结构" in msgs[-2]["content"]
    assert msgs[-1]["role"] == "user" and "只输出一个合法 JSON" in msgs[-1]["content"]


def test_malformed_three_strikes(repo: Path):
    """连续 3 轮畸形 → status=error。"""
    stub = ScriptedLLM(["我不知道", "还是不知道", "```json\n{broken\n```"])
    r = asyncio.run(localize(repo, ISSUE, max_steps=12, llm=stub, **FAST))

    assert r["status"] == "error", r
    assert r["steps"] == 0
    assert "畸形" in r.get("error", ""), r.get("error")
    assert len(stub.calls) == 3                                # 恰好 3 次机会


def test_tool_error_fed_back(repo: Path):
    """dispatch 返回 ok:false：循环不崩，error 文案喂回模型。"""
    stub = ScriptedLLM([
        act("读不存在的文件", "read_file", {"rel_path": "src/main/java/com/example/Nope.java"}),
        act("路径穿越试试", "read_file", {"rel_path": "../../etc/passwd"}),
        act("调不存在的工具", "hack_repo", {}),
        act("grep 坏正则", "grep_search", {"pattern": "([unclosed"}),
        submit("查不到", [], []),
    ])
    r = asyncio.run(localize(repo, ISSUE, max_steps=12, llm=stub, **FAST))

    assert r["status"] == "submitted", r
    assert r["steps"] == 5, r["steps"]
    # 每轮错误都出现在下一轮上下文的 observation 里
    o = user_msgs(stub.calls, 1)
    assert any("[工具错误]" in m and "not found" in m for m in o), o
    o = user_msgs(stub.calls, 2)
    assert any("[工具错误]" in m and "rejected" in m for m in o), o
    o = user_msgs(stub.calls, 3)
    assert any("[工具错误]" in m and "unknown tool" in m for m in o), o
    o = user_msgs(stub.calls, 4)
    assert any("[工具错误]" in m and "invalid regex" in m for m in o), o


def test_rolling_summary(repo: Path):
    """>30 轮触发滚动摘要：早期 thought 进摘要，消息数被压缩。"""
    n_actions = 31
    responses = [act(f"第{i}轮探路", "list_dir", {"rel_path": "."}) for i in range(n_actions)]
    responses.append(submit("够了", [FOO], [[6, 12]]))
    stub = ScriptedLLM(responses)
    r = asyncio.run(localize(repo, ISSUE, max_steps=32, llm=stub, **FAST))

    assert r["status"] == "submitted", r
    assert r["steps"] == 32, r["steps"]
    assert len(r["thought_history"]) == 32                     # 摘要不砍 thought_history
    intro = stub.calls[-1][1]["content"]                       # 最后一轮的首条 user 消息
    assert "早期探索摘要" in intro, intro[:300]
    assert "第0轮探路" in intro                                 # 最早一轮的证据保留在摘要里
    assert "第30轮探路" not in intro                            # 近期轮次仍在完整历史里，不在摘要
    # 压缩生效：最后一轮消息数 < 完整 32 轮逐条回放所需（2+2*31=64）
    assert len(stub.calls[-1]) < 2 + 2 * n_actions, len(stub.calls[-1])


def test_low_budget_hint(repo: Path):
    """预算剩 2 步时 observation 尾部出现收敛提醒，且只出现一次。"""
    stub = ScriptedLLM([
        act("一", "list_dir", {"rel_path": "."}),
        act("二", "list_dir", {"rel_path": "src"}),
        act("三", "list_dir", {"rel_path": "src/main"}),
        submit("收敛", [FOO], [[6, 12]]),
    ])
    r = asyncio.run(localize(repo, ISSUE, max_steps=4, llm=stub, **FAST))

    assert r["status"] == "submitted" and r["steps"] == 4, r
    # max_steps=4：第 2 步后（剩 2 步）提醒注入该轮 observation，第 3 轮起可见
    assert not any("只剩 2 步" in m for m in user_msgs(stub.calls, 1))
    assert any("工具预算只剩 2 步" in m for m in user_msgs(stub.calls, 2))
    joined = "\n".join(user_msgs(stub.calls, 3))
    assert joined.count("工具预算只剩 2 步") == 1, "软提醒应恰好注入一次"
    assert "最后 1 步" in joined and "必须输出 submit" in joined, "最后一轮应有硬性指令"
    assert joined.count("最后 1 步") == 1, "硬性指令应恰好注入一次"


def test_llm_env_error(repo: Path):
    """LLM 一直抛（429 模拟）→ 重试 3 次后 env_error 收场，不抛给上层。"""
    stub = RaisingLLM()
    r = asyncio.run(localize(repo, ISSUE, max_steps=12, llm=stub, **FAST))

    assert r["status"] == "error", r
    assert "429" in r.get("env_error", ""), r.get("env_error")
    assert stub.n == 4                                          # 1 次原始 + 3 次重试


def test_repo_dir_missing():
    """repo_dir 不存在 → 直接 error，不进循环。"""
    r = asyncio.run(localize(Path(tempfile.gettempdir()) / "definitely-not-here-xyz",
                             ISSUE, max_steps=4, llm=ScriptedLLM([]), **FAST))
    assert r["status"] == "error" and "不存在" in r.get("error", ""), r


# ── runner ───────────────────────────────────────────────────

def main() -> int:
    tests = [
        test_submit_path, test_budget_exhausted,
        test_malformed_then_recover, test_malformed_three_strikes,
        test_tool_error_fed_back, test_rolling_summary,
        test_low_budget_hint, test_llm_env_error,
    ]
    failed = 0
    with tempfile.TemporaryDirectory(prefix="localizer-test-") as td:
        repo = build_mini_repo(td)
        for t in tests:
            try:
                t(repo)
                print(f"PASS  {t.__name__}")
            except AssertionError as e:
                failed += 1
                print(f"FAIL  {t.__name__}: {e}")
            except Exception as e:
                failed += 1
                print(f"ERROR {t.__name__}: {type(e).__name__}: {e}")
        try:
            test_repo_dir_missing()
            print("PASS  test_repo_dir_missing")
        except Exception as e:
            failed += 1
            print(f"FAIL  test_repo_dir_missing: {type(e).__name__}: {e}")

    total = len(tests) + 1
    print(f"\n{total - failed}/{total} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
