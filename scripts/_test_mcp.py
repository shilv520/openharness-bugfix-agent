"""MCP server 端到端测试：真起子进程、真走 stdio JSON-RPC。

快测（默认，零 LLM 成本）:
  1. initialize 握手要快（懒加载生效，Codex 启动超时 ~10s 内必须回）
  2. notifications/initialized 不得回包（MCP 规范；旧版会错回 error）
  3. tools/list = 19 个工具（6 新 + 5 旧 bugfix + 8 skill）
  4. ping 有响应
  5. run_java_tests 硬裁判 fail-to-pass：buggy 版必挂、golden 版必过
  6. list_skill_drafts / latest_eval_report 返回真实数据

live 测（--live，烧真实 API，一次 bugfix_pipeline ~2-5min）:
  7. bugfix_pipeline 真修 Math-intdiv 风格 bug → 返回的 fixed_code
     再喂 run_java_tests 隐藏测试 → 硬裁判 pass（管线+裁判全走 MCP）
  8. 效果闭环：run_java_tests 带 session_id → 判定回写轨迹 hard_verdict

用法: python scripts/_test_mcp.py [--live]
"""
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# ── 测试用 Java 素材（Math-intdiv-01 同构）──
BUGGY = """public class Bug {
    public static double div(int a, int b) { return a / b; }
}
"""
GOLDEN = """public class Bug {
    public static double div(int a, int b) {
        if (b == 0) {
            throw new ArithmeticException("/ by zero");
        }
        return (double) a / b;
    }
}
"""
TEST = """public class TestBug {
    public static void main(String[] args) {
        if (Math.abs(Bug.div(1, 2) - 0.5) > 1e-9) System.exit(1);
        try {
            Bug.div(1, 0);
            System.exit(2);
        } catch (ArithmeticException e) { /* expected */ }
        System.out.println("PASS");
    }
}
"""
# golden 修复的 unified diff（真实模型最常输出的形状）
DIFF = ("--- a/Bug.java\n+++ b/Bug.java\n@@ -1,3 +1,8 @@\n"
        " public class Bug {\n"
        "-    public static double div(int a, int b) { return a / b; }\n"
        "+    public static double div(int a, int b) {\n"
        "+        if (b == 0) {\n"
        "+            throw new ArithmeticException(\"/ by zero\");\n"
        "+        }\n"
        "+        return (double) a / b;\n"
        "+    }\n"
        " }\n")

# 只回修好的方法、不回类的形状（2026-11-07 live 实测：模型给了 144 字符的 div() 方法体）
FRAGMENT = """public static double div(int a, int b) {
    if (b == 0) {
        throw new ArithmeticException("/ by zero");
    }
    return (double) a / b;
}
"""

PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}" + (f" — {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))


class Client:
    def __init__(self):
        self.errlog = open(ROOT / "data" / "_mcp_test_stderr.log", "w", encoding="utf-8")
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        self.p = subprocess.Popen(
            [sys.executable, str(ROOT / "mcp_server" / "mcp_server.py"), "--stdio"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.errlog,
            cwd=str(ROOT), env=env,
        )
        self.q = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()
        self._id = 0

    def _reader(self):
        for line in self.p.stdout:
            self.q.put(line)

    def notify(self, method, params=None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.p.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
        self.p.stdin.flush()

    def call(self, method, params=None, timeout=60):
        self._id += 1
        msg = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            msg["params"] = params
        self.p.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
        self.p.stdin.flush()
        t0 = time.time()
        line = self.q.get(timeout=timeout)
        resp = json.loads(line.decode("utf-8", errors="replace"))
        resp["_elapsed"] = time.time() - t0
        return resp

    def tool(self, name, args=None, timeout=120):
        resp = self.call("tools/call", {"name": name, "arguments": args or {}}, timeout=timeout)
        r = resp.get("result", {})
        try:
            payload = json.loads(r.get("content", [{}])[0].get("text", "{}"))
        except Exception:
            payload = {"_raw": r.get("content")}
        payload["_isError"] = r.get("isError", False)
        payload["_elapsed"] = resp.get("_elapsed", -1)
        return payload

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=5)
        except Exception:
            self.p.kill()
        self.errlog.close()


def main():
    live = "--live" in sys.argv
    c = Client()
    try:
        # 1. initialize 握手
        print("== 1. initialize 握手 ==")
        t0 = time.time()
        r = c.call("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "test-client", "version": "0.1"},
        }, timeout=30)
        el = time.time() - t0
        info = r.get("result", {}).get("serverInfo", {})
        check("initialize 快速响应（懒加载）", el < 8, f"{el:.2f}s")
        check("protocolVersion=2024-11-05",
              r.get("result", {}).get("protocolVersion") == "2024-11-05")
        check("serverInfo", info.get("name") == "openharness-bugfix-mcp", str(info.get("version")))

        # 2. 通知不得回包：发 initialized 后立刻发 tools/list，
        #    下一条读到的必须是 tools/list 的响应（id=2），而不是通知的 error
        print("== 2. notifications 不回包 ==")
        c.notify("notifications/initialized")
        r = c.call("tools/list", timeout=120)  # id=2
        check("通知后首条响应属于 tools/list", r.get("id") == 2, f"got id={r.get('id')}")

        # 3. 工具清单
        tools = r.get("result", {}).get("tools", [])
        names = {t["name"] for t in tools}
        expect_new = {"bugfix_pipeline", "run_java_tests", "induce_skills",
                      "list_skill_drafts", "promote_skill", "latest_eval_report"}
        expect_old = {"query_defects4j", "analyze_code", "generate_patch",
                      "run_test", "full_bugfix"}
        expect_skill = {"list_skills", "load_skill", "search_skills", "download_skill",
                        "create_skill", "update_skill", "recommend_skill_action", "assign_skill"}
        check(f"工具总数 19（实到 {len(tools)}）", len(tools) == 19)
        check("6 个新工具齐", expect_new <= names, str(expect_new - names) if expect_new - names else "")
        check("5 个旧 bugfix 工具齐", expect_old <= names)
        check("8 个 skill 工具齐", expect_skill <= names, str(expect_skill - names) if expect_skill - names else "")

        # 4. ping
        print("== 3. ping ==")
        r = c.call("ping", timeout=30)
        check("ping → {}", r.get("result") == {})

        # 5. 硬裁判 fail-to-pass
        print("== 4. run_java_tests 硬裁判 ==")
        r = c.tool("run_java_tests", {"source_code": BUGGY, "test_code": TEST}, timeout=180)
        check("buggy 版判 fail", r.get("status") == "fail", f"status={r.get('status')} exit={r.get('exit_code')}")
        r = c.tool("run_java_tests", {"source_code": GOLDEN, "test_code": TEST}, timeout=180)
        check("golden 版判 pass", r.get("status") == "pass", f"status={r.get('status')} stdout={r.get('stdout','').strip()}")
        # diff + base_code → 服务端重放后应 pass；只给 diff 不给 base → 明确报 diff_input
        r = c.tool("run_java_tests", {"source_code": DIFF, "base_code": BUGGY, "test_code": TEST}, timeout=180)
        check("diff+base_code 重放后判 pass", r.get("status") == "pass",
              f"status={r.get('status')} detail={r.get('detail','')} stderr={r.get('stderr','')[:150]}")
        r = c.tool("run_java_tests", {"source_code": DIFF, "test_code": TEST}, timeout=60)
        check("裸 diff 明确报 diff_input（不硬编）", r.get("status") == "diff_input")
        r = c.tool("run_java_tests", {"source_code": FRAGMENT, "base_code": BUGGY, "test_code": TEST}, timeout=180)
        check("方法片段+base_code 嫁接后判 pass", r.get("status") == "pass",
              f"status={r.get('status')} detail={r.get('detail','')[:200]}")
        r = c.tool("run_java_tests", {"source_code": FRAGMENT, "test_code": TEST}, timeout=60)
        check("裸方法片段明确报 extract_error（不硬判）", r.get("status") == "extract_error")

        # 6. 进化闭环查询 + 评测报告
        print("== 5. 自我进化 / 报告查询 ==")
        r = c.tool("list_skill_drafts", timeout=240)  # 首次要 import server（重）
        drafts = r.get("drafts", r.get("skills", []))
        n = len(drafts) if isinstance(drafts, list) else r
        check("list_skill_drafts 有数据", not r.get("_isError") and not r.get("error"), f"count={n}")
        r = c.tool("latest_eval_report", {"kind": "d4j"}, timeout=60)
        content = r.get("content", "")
        check("latest_eval_report(d4j) 读到真报告",
              "resolved" in content or "83" in content, f"file={r.get('file')}")

        # 7. live：旗舰工具全链路
        if live:
            print("== 6. [LIVE] bugfix_pipeline 真修 + 硬裁判 ==")
            r = c.tool("bugfix_pipeline", {
                "code": BUGGY,
                "language": "java",
                "description": ("Bug.div 应做浮点除法：div(1,2) 必须返回 0.5（现在整数除法返回 0.0）；"
                                "除数为 0 时必须抛 ArithmeticException。类名保持 Bug，方法签名不变。"),
            }, timeout=900)
            check("pipeline success", r.get("success") is True,
                  f"status={r.get('status')} error={r.get('error')} elapsed={r.get('_elapsed',0):.0f}s")
            fixed = r.get("fixed_code") or ""
            check("fixed_code 非空", bool(fixed.strip()), f"len={len(fixed)}")
            print(f"  planned_agents={r.get('planned_agents')}")
            print(f"  fixed_code[:300]={fixed[:300]!r}")
            if fixed.strip():
                sid = r.get("session_id") or ""
                j = c.tool("run_java_tests", {"source_code": fixed, "base_code": BUGGY,
                                              "test_code": TEST, "session_id": sid}, timeout=180)
                check("[LIVE] 修复过硬裁判（fail-to-pass 闭环）", j.get("status") == "pass",
                      f"status={j.get('status')} exit={j.get('exit_code')} detail={j.get('detail','')[:300]} stderr={j.get('stderr','')[:200]}")
                # 效果闭环：带 session_id 的判定必须回写轨迹文件
                wb = j.get("verdict_writeback") or {}
                check("[LIVE] 硬判定回写成功（verdict_writeback）", wb.get("applied") is True,
                      f"writeback={wb}")
                if sid:
                    import glob as _g
                    files = _g.glob(f"data/trajectories/{sid}_*.json")
                    ok_hv = False
                    if files:
                        d = json.load(open(files[0], encoding="utf-8"))
                        ok_hv = (d.get("hard_verdict") or {}).get("status") == j.get("status")
                        fr = d.get("final_result") or {}
                        print(f"  traj: bug_type={fr.get('bug_type')} "
                              f"fixed_code_len={len(fr.get('fixed_code') or '')} "
                              f"skills_used={fr.get('skills_used')}")
                    check("[LIVE] hard_verdict 落盘可查", ok_hv, f"trajectory_files={len(files)}")
        else:
            print("== 6. [LIVE] 跳过（加 --live 跑真 LLM 全链路）==")

    finally:
        c.close()

    print(f"\n结果: {PASS} PASS / {FAIL} FAIL")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
