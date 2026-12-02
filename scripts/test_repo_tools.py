"""F4 离线单测 — agent/repo_tools.py repo 检索工具三件套。

零网络、零 API、零外部命令：tempfile 造 mini java 树。
运行: python scripts/test_repo_tools.py   （全过才返回退出码 0）

覆盖: 正常读/搜/通配/列目录/树、截断护栏（read 2000 / tree 4000 / 命中 160）、
路径穿越攻击（../、嵌套、反斜杠、posix/windows 绝对路径、盘符相对、UNC、
Windows 设备名、符号链接文件/目录出界）、二进制容错、不存在路径、
坏参数永不抛、统一返回形状、dispatch/tool_manifest。
末尾附 data/defects4j/framework 真实树验收（目录缺失自动跳过）。
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from agent.repo_tools import (MAX_CONTENT, MAX_GREP_HITS, MAX_HIT_LINE,
                              MAX_TREE_CONTENT, RepoTools)

PASS = FAIL = SKIP = 0
FAILED = []


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"[PASS] {name}")
    else:
        FAIL += 1
        FAILED.append(name)
        print(f"[FAIL] {name}  detail={str(detail)[:200]}")


def skip(name, reason):
    global SKIP
    SKIP += 1
    print(f"[SKIP] {name}  ({reason})")


MATH_UTILS = '''package com.example;

public class MathUtils {
    public static double divide(double a, double b) {
        if (b == 0) {
            throw new ArithmeticException("division by zero");
        }
        return a / b;
    }

    public static long factorial(int n) {
        long r = 1;
        for (int i = 2; i <= n; i++) {
            r *= i;
        }
        return r;
    }
}
'''


def build_repo(repo: Path) -> None:
    """mini java 树：src 布局 + 深层文件 + 大文件 + 二进制 + .git 噪音。

    newline="\\n" 写死 LF，否则 Windows 文本模式落盘变 CRLF，精确内容断言全歪。
    """
    w = lambda p, s: p.write_text(s, encoding="utf-8", newline="\n")  # noqa: E731
    (repo / "src/main/java/com/example/deep/a/b/c").mkdir(parents=True)
    (repo / "src/test/java/com/example").mkdir(parents=True)
    w(repo / "src/main/java/com/example/MathUtils.java", MATH_UTILS)
    long_line = "// " + "L" * 300 + " LONGLINE_END"
    w(repo / "src/main/java/com/example/StringUtils.java",
      "package com.example;\n\npublic class StringUtils {\n    " + long_line + "\n}\n")
    w(repo / "src/test/java/com/example/MathUtilsTest.java",
      "package com.example;\n\npublic class MathUtilsTest {\n"
      "    void testDivide() {\n        MathUtils.divide(1, 0);\n    }\n}\n")
    w(repo / "src/main/java/com/example/deep/a/b/c/Level7.java", "class Level7 {}\n")
    w(repo / "Top.java", "class Top {}\n")
    w(repo / "big.txt", "".join(f"line {i} payload\n" for i in range(1, 501)))
    (repo / "data.bin").write_bytes(b"\x00\x01\x02\x03BINARY\xff\xfe")
    w(repo / "pom.xml", "<project/>\n")
    (repo / ".git").mkdir()
    w(repo / ".git/config", "[core]\n")


def main() -> bool:
    tmp = Path(tempfile.mkdtemp(prefix="repo_tools_test_"))
    results = []          # 收集全部返回值，最后统一做形状+护栏断言

    def T(res):           # 登记 + 透传
        results.append(res)
        return res

    try:
        repo = tmp / "repo"
        repo.mkdir()
        secret = tmp / "secret"
        secret.mkdir()
        (secret / "outside.txt").write_text("TOP_SECRET_OUTSIDE", encoding="utf-8")
        build_repo(repo)
        rt = RepoTools(repo)

        # ── 1. read_file ──────────────────────────────────────────
        r = T(rt.read_file("src/main/java/com/example/MathUtils.java"))
        check("read_file 正常读取",
              r["ok"] and "divide" in r["content"] and not r["truncated"]
              and r["meta"]["total_lines"] == len(MATH_UTILS.splitlines())
              and r["meta"]["total_chars"] == len(MATH_UTILS), r)

        big_text = "".join(f"line {i} payload\n" for i in range(1, 501))
        r = T(rt.read_file("big.txt", offset=0, max_chars=50))
        check("read_file 截断触发 + 报总量",
              r["ok"] and r["truncated"] and r["content"] == big_text[:50]
              and r["meta"]["total_lines"] == 500
              and r["meta"]["total_chars"] == len(big_text), r["meta"])

        r = T(rt.read_file("big.txt", offset=15, max_chars=10))
        check("read_file offset 续读", r["ok"] and r["content"] == big_text[15:25], r)

        r = T(rt.read_file("big.txt", max_chars=999999))
        check("read_file max_chars 超护栏被钳到 2000",
              r["ok"] and len(r["content"]) <= MAX_CONTENT and r["truncated"], len(r["content"]))

        r = T(rt.read_file("big.txt", offset=10 ** 7))
        check("read_file offset 越过 EOF 容错",
              r["ok"] and r["content"] == "" and r["meta"]["offset_beyond_eof"], r)

        r = T(rt.read_file("src/Nope.java"))
        check("read_file 不存在路径", not r["ok"] and "not found" in r["error"], r)

        r = T(rt.read_file("src/main"))
        check("read_file 指到目录报错", not r["ok"] and "directory" in r["error"], r)

        r = T(rt.read_file("data.bin"))
        check("read_file 二进制容错",
              r["ok"] and r["meta"]["binary"] and "binary file" in r["content"], r)

        # ── 2. grep_search ────────────────────────────────────────
        r = T(rt.grep_search(r"divide", path_glob="*.java"))
        locs = {(h["file"], h["line"]) for h in r["meta"]["hits"]}
        check("grep 正常命中 文件:行号",
              r["ok"] and r["meta"]["hit_count"] >= 2
              and ("src/main/java/com/example/MathUtils.java", 4) in locs
              and "MathUtils.java:4:" in r["content"], locs)
        check("grep path_glob 过滤生效",
              all(h["file"].endswith(".java") for h in r["meta"]["hits"]), r["meta"]["hits"])

        r = T(rt.grep_search("LONGLINE_END"))
        check("grep 单条命中 ≤160 字符",
              r["ok"] and r["meta"]["hit_count"] == 1
              and len(r["meta"]["hits"][0]["text"]) <= MAX_HIT_LINE,
              [len(h["text"]) for h in r["meta"]["hits"]])

        r = T(rt.grep_search("payload", max_hits=5))
        check("grep max_hits 生效 + more 标记",
              r["ok"] and r["meta"]["hit_count"] == 5 and r["meta"]["more_hits_exist"], r["meta"])

        r = T(rt.grep_search(""))
        check("grep 空正则命中数不超默认上限 50",
              r["ok"] and r["meta"]["hit_count"] <= MAX_GREP_HITS, r["meta"]["hit_count"])

        r = T(rt.grep_search("payload", path_glob="*.java"))
        check("grep path_glob 无匹配返回空而非报错", r["ok"] and r["meta"]["hit_count"] == 0, r)

        r = T(rt.grep_search("([a-z"))
        check("grep 坏正则返回 error 不抛", not r["ok"] and "regex" in r["error"], r)

        r = T(rt.grep_search("ZZZ_NOT_EXIST_ANYWHERE"))
        check("grep 零命中", r["ok"] and r["meta"]["hit_count"] == 0 and r["content"] == "", r)

        r = T(rt.grep_search("BINARY"))
        check("grep 二进制文件跳过不崩",
              r["ok"] and r["meta"]["binary_skipped"] >= 1 and r["meta"]["hit_count"] == 0, r["meta"])

        r = T(rt.grep_search("core"))
        check("grep 不进 .git 噪音目录", r["ok"] and r["meta"]["hit_count"] == 0, r["meta"])

        # ── 3. glob_search ────────────────────────────────────────
        r = T(rt.glob_search("*.java"))
        check("glob *.java 全命中（相对 posix 路径）",
              r["ok"] and r["meta"]["total_matches"] == 5
              and all(h.endswith(".java") for h in r["meta"]["hits"])
              and "Top.java" in r["meta"]["hits"], r["meta"]["hits"])

        r = T(rt.glob_search("*Test.java"))
        check("glob basename 通配",
              r["ok"] and r["meta"]["hits"] == ["src/test/java/com/example/MathUtilsTest.java"],
              r["meta"]["hits"])

        r = T(rt.glob_search("*"))
        check("glob 遍历排除 .git",
              r["ok"] and not any(h.startswith(".git") for h in r["meta"]["hits"]),
              r["meta"]["hits"])

        r = T(rt.glob_search("*.java", max_hits=2))
        check("glob max_hits 截断 + total 报全量",
              r["ok"] and len(r["meta"]["hits"]) == 2 and r["meta"]["total_matches"] == 5
              and r["truncated"], r["meta"])

        r = T(rt.glob_search("no_such_pattern_*"))
        check("glob 零命中不报错", r["ok"] and r["meta"]["hit_count"] == 0, r)

        # ── 4. list_dir ───────────────────────────────────────────
        r = T(rt.list_dir("src/main/java/com/example"))
        check("list_dir 正常（目录带 / 且排前）",
              r["ok"] and "MathUtils.java" in r["meta"]["entries"]
              and "deep/" in r["meta"]["entries"]
              and r["meta"]["entries"][0].endswith("/"), r["meta"]["entries"])

        r = T(rt.list_dir("."))
        check("list_dir 根目录",
              r["ok"] and "pom.xml" in r["meta"]["entries"] and "src/" in r["meta"]["entries"],
              r["meta"]["entries"])

        r = T(rt.list_dir(".git"))
        check("list_dir 显式指名 .git 可见（设计如此）",
              r["ok"] and "config" in r["meta"]["entries"], r)

        r = T(rt.list_dir("nope_dir"))
        check("list_dir 不存在路径", not r["ok"] and "not found" in r["error"], r)

        r = T(rt.list_dir("pom.xml"))
        check("list_dir 指到文件报错", not r["ok"] and "not a directory" in r["error"], r)

        # ── 5. repo_tree ──────────────────────────────────────────
        r = T(rt.repo_tree())
        check("repo_tree 默认(.java, 深度4) 显示根级 Top.java",
              r["ok"] and "Top.java" in r["content"] and "Level7.java" not in r["content"]
              and r["meta"]["files_beyond_depth"] >= 1, r["content"][:300])

        r = T(rt.repo_tree(max_depth=6))
        check("repo_tree 深度6 命中 MathUtils；deep/ 留骨架但超深叶子被截；.git 剪掉",
              r["ok"] and "MathUtils.java" in r["content"] and "Level7.java" not in r["content"]
              and "deep/" in r["content"] and ".git" not in r["content"]
              and r["meta"]["files_beyond_depth"] >= 1,
              r["content"][:400])

        r = T(rt.repo_tree(max_depth=2, only_ext=None))
        check("repo_tree only_ext=None 显示全部文件",
              r["ok"] and "big.txt" in r["content"] and "pom.xml" in r["content"]
              and "data.bin" in r["content"], r["content"][:300])

        many = repo / "many"
        many.mkdir()
        for i in range(300):
            (many / f"F{i:03d}.java").write_text(f"class F{i:03d} {{}}\n", encoding="utf-8")
        r = T(rt.repo_tree(max_depth=2))
        check("repo_tree 截断护栏（300 文件 → clipped + ≤4000 字符）",
              r["ok"] and r["truncated"] and len(r["content"]) <= MAX_TREE_CONTENT
              and "clipped" in r["content"], f"len={len(r['content'])}")

        # ── 6. 路径穿越攻击 ───────────────────────────────────────
        attacks = [
            ("../ 逃逸到兄弟目录", "../secret/outside.txt"),
            ("../../ 深穿越", "../../etc/passwd"),
            ("合法前缀+嵌套穿越", "src/../../secret/outside.txt"),
            ("反斜杠穿越", "..\\secret\\outside.txt"),
            ("posix 绝对路径", "/etc/passwd"),
            ("windows 绝对路径", "C:/Windows/win.ini"),
            ("windows 绝对路径(反斜杠)", "C:\\Windows\\system32\\drivers\\etc\\hosts"),
            ("盘符相对路径", "C:Windows/system.ini"),
            ("UNC 路径", "//localhost/c$/Windows/win.ini"),
            ("裸 ..", ".."),
            ("多层点混合", "src/main/../../../.."),
        ]
        all_blocked = True
        for label, attack in attacks:
            r = T(rt.read_file(attack))
            blocked = (not r["ok"]) and "TOP_SECRET" not in r["content"]
            all_blocked = all_blocked and blocked
            if not blocked:
                print(f"    攻击未被拦: {label} -> {str(r)[:160]}")
        check(f"read_file 拦截全部 {len(attacks)} 种穿越攻击", all_blocked)

        r = T(rt.list_dir("../secret"))
        check("list_dir 拦截 ../ 穿越", not r["ok"] and "TOP_SECRET" not in r["content"], r)
        r = T(rt.list_dir("C:/Windows"))
        check("list_dir 拦截绝对路径", not r["ok"], r)

        if os.name == "nt":
            r = T(rt.read_file("NUL"))
            check("windows 设备名 NUL 拦截（防控制台挂起）",
                  not r["ok"] and "rejected" in r["error"], r)
            r = T(rt.read_file("src/main/CON"))
            check("windows 设备名嵌套 CON 拦截", not r["ok"], r)
        else:
            skip("windows 设备名拦截", "非 Windows 平台")

        # 符号链接出界的「逻辑证明」：不依赖 OS 是否允许建 symlink。
        # 守卫 = resolve() 展开链接后做 relative_to(root)；直接验证这个谓词对
        # 「解析后落在 root 外」的目标判否——真实 symlink 走的正是同一条路径。
        check("守卫谓词 _inside 对 root 外目标判否",
              rt._inside(secret / "outside.txt") is False)
        check("守卫谓词 _inside 对 root 内目标判真",
              rt._inside(repo / "pom.xml") is True)
        try:
            rt._resolve("../secret/outside.txt")
            check("_resolve 对「解析后出界」路径抛 PermissionError", False, "未抛异常")
        except PermissionError:
            check("_resolve 对「解析后出界」路径抛 PermissionError", True)

        try:
            os.symlink(str(secret / "outside.txt"), str(repo / "leak_file.txt"))
            os.symlink(str(secret), str(repo / "leak_dir"), target_is_directory=True)
            sym_ok = True
        except OSError as e:
            sym_ok = False
            skip("符号链接出界·真链接（3 项）", f"系统不允许创建符号链接: {e}")
        if sym_ok:
            r = T(rt.read_file("leak_file.txt"))
            check("符号链接文件出界拦截",
                  not r["ok"] and "TOP_SECRET" not in r["content"], r.get("error"))
            r = T(rt.list_dir("leak_dir"))
            check("符号链接目录出界拦截(list_dir)", not r["ok"], r.get("error"))
            r = T(rt.grep_search("TOP_SECRET"))
            r2 = T(rt.glob_search("leak*"))
            check("出界符号链接对 grep/glob 遍历不可见",
                  r["ok"] and r["meta"]["hit_count"] == 0 and r2["meta"]["hit_count"] == 0,
                  (r["meta"], r2["meta"]))

        # ── 7. dispatch / manifest ────────────────────────────────
        r = T(rt.dispatch("read_file", {"rel_path": "pom.xml"}))
        check("dispatch 正常分发", r["ok"] and "<project/>" in r["content"], r)
        r = T(rt.dispatch("grep_search", {"pattern": "factorial"}))
        check("dispatch grep", r["ok"] and r["meta"]["hit_count"] == 1, r["meta"])
        r = T(rt.dispatch("no_such_tool", {}))
        check("dispatch 未知工具返回 error", not r["ok"] and "unknown tool" in r["error"], r)

        from agent.repo_tools import TOOLS
        check("TOOLS 覆盖 HITL 白名单工具名(server.py:174)",
              {"read_file", "grep_search", "glob_search"} <= set(TOOLS), TOOLS)
        check("TOOLS 与 RepoTools 实际方法一一对应",
              all(callable(getattr(rt, t, None)) for t in TOOLS), TOOLS)

        # ── 8. 坏参数永不抛 ───────────────────────────────────────
        fuzz = [
            ("read_file", (None,), {}),
            ("read_file", ("",), {}),
            ("read_file", ("   ",), {}),
            ("read_file", ("big.txt",), {"offset": "abc"}),
            ("read_file", ("big.txt",), {"offset": -5, "max_chars": -1}),
            ("grep_search", (None,), {}),
            ("grep_search", ("payload",), {"max_hits": "xyz"}),
            ("grep_search", (123,), {}),
            ("glob_search", (None,), {}),
            ("list_dir", (123,), {}),
            ("repo_tree", (), {"max_depth": -3}),
            ("repo_tree", (), {"max_depth": 99, "only_ext": "java"}),
            ("repo_tree", (), {"only_ext": ()}),
            ("dispatch", ("read_file", {"bad_kwarg": 1}), {}),
            ("dispatch", ("read_file", None), {}),
        ]
        no_raise = True
        for tool, args, kwargs in fuzz:
            try:
                r = T(getattr(rt, tool)(*args, **kwargs))
                if not (isinstance(r, dict) and "ok" in r and (r["ok"] or "error" in r)):
                    no_raise = False
                    print(f"    形状异常: {tool}{args} -> {str(r)[:120]}")
            except Exception as e:
                no_raise = False
                print(f"    抛异常: {tool}{args} -> {type(e).__name__}: {e}")
        check(f"坏参数 fuzz {len(fuzz)} 例全部不抛且形状合法", no_raise)

        # ── 9. 统一形状 + content 护栏总检 ────────────────────────
        shape_ok, worst = True, None
        for i, r in enumerate(results):
            keys_ok = ({"ok", "content", "truncated", "meta"} <= set(r)
                       and (r["ok"] or "error" in r))
            limit = MAX_TREE_CONTENT if "files_shown" in r.get("meta", {}) else MAX_CONTENT
            len_ok = isinstance(r["content"], str) and len(r["content"]) <= limit
            if not (keys_ok and len_ok):
                shape_ok, worst = False, (i, keys_ok, len_ok, len(r.get("content", "")))
                break
        check(f"全部 {len(results)} 个返回形状统一 + content 护栏达标", shape_ok, worst)

        acceptance()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n{'=' * 56}")
    print(f"结果: PASS={PASS}  FAIL={FAIL}  SKIP={SKIP}")
    if FAILED:
        print("失败项:")
        for name in FAILED:
            print(f"  - {name}")
    return FAIL == 0


def acceptance() -> None:
    """真实树验收：data/defects4j/framework（缺失则跳过）。"""
    print(f"\n{'=' * 56}\n真实树验收: data/defects4j/framework")
    real = ROOT / "data" / "defects4j" / "framework"
    if not real.is_dir():
        skip("真实树验收", "data/defects4j/framework 不存在")
        return
    rt = RepoTools(real)

    # framework 里最浅的 .java 也在 depth 5，formatter 的深到 9。
    # d4 演示「骨架保留」：叶子还没到但通向 java 的包目录已可见；d8 能显示浅层 .java。
    t0 = time.time()
    tree4 = rt.repo_tree(max_depth=4, only_ext=(".java",))
    tree = rt.repo_tree(max_depth=8, only_ext=(".java",))
    t_tree = time.time() - t0
    t0 = time.time()
    grep1 = rt.grep_search(r"public\s+(?:final\s+)?class\s+\w+", path_glob="lib/formatter/*")
    t_grep1 = time.time() - t0
    t0 = time.time()
    grep2 = rt.grep_search(r"class\b")            # 全 repo 无过滤，验证护栏+性能
    t_grep2 = time.time() - t0
    t0 = time.time()
    tree_all = rt.repo_tree(max_depth=12, only_ext=None)  # 故意放大，验证 4000 护栏必截断
    t_tree_all = time.time() - t0

    print(f"repo_tree(java,d4) 骨架: dirs_shown={tree4['meta'].get('dirs_shown')} "
          f"files_shown={tree4['meta'].get('files_shown')} "
          f"beyond_depth={tree4['meta'].get('files_beyond_depth')}")
    for ln in tree4["content"].splitlines()[:6]:
        print("   | " + ln)
    print(f"repo_tree(java,d8): ok={tree['ok']} truncated={tree['truncated']} "
          f"len={len(tree['content'])} files_shown={tree['meta'].get('files_shown')} "
          f"dirs_shown={tree['meta'].get('dirs_shown')} "
          f"beyond_depth={tree['meta'].get('files_beyond_depth')} ({t_tree:.2f}s)")
    print(f"grep(formatter 类声明): hits={grep1['meta'].get('hit_count')} "
          f"scanned={grep1['meta'].get('files_scanned')} len(content)={len(grep1['content'])} "
          f"({t_grep1:.2f}s)")
    for ln in grep1["content"].splitlines()[:3]:
        print("   | " + ln)
    print(f"grep(全 repo 'class'): hits={grep2['meta'].get('hit_count')} "
          f"more={grep2['meta'].get('more_hits_exist')} scanned={grep2['meta'].get('files_scanned')} "
          f"binary_skipped={grep2['meta'].get('binary_skipped')} "
          f"len(content)={len(grep2['content'])} ({t_grep2:.2f}s)")
    print(f"repo_tree(全量,d12): truncated={tree_all['truncated']} "
          f"len={len(tree_all['content'])} (护栏 {MAX_TREE_CONTENT}) ({t_tree_all:.2f}s)")

    ok = (tree["ok"] and tree4["ok"] and grep1["ok"] and grep2["ok"] and tree_all["ok"]
          # d8 能看到浅层 .java 文件
          and tree["meta"].get("files_shown", 0) > 0 and ".java" in tree["content"]
          # d4 文件叶子还没到，但骨架（包目录）已撑起来 = 新剪枝行为生效
          and tree4["meta"].get("dirs_shown", 0) > 0
          and tree4["meta"].get("files_beyond_depth", 0) > 0
          # grep 命中合理且护栏达标
          and grep1["meta"].get("hit_count", 0) > 0 and len(grep1["content"]) <= MAX_CONTENT
          and len(grep2["content"]) <= MAX_CONTENT
          and grep2["meta"].get("hit_count", 0) <= MAX_GREP_HITS
          and grep2["meta"].get("more_hits_exist") is True   # 全 repo class 命中必然触顶
          # tree 护栏：4000 上限，放大后必截断
          and len(tree["content"]) <= MAX_TREE_CONTENT
          and len(tree_all["content"]) <= MAX_TREE_CONTENT and tree_all["truncated"])
    check("真实树验收：输出合理且全部被护栏管住", ok,
          {"tree4": tree4["meta"], "tree8": tree["meta"], "grep1_n": grep1["meta"].get("hit_count"),
           "grep2_n": grep2["meta"].get("hit_count"),
           "lens": (len(tree["content"]), len(grep1["content"]), len(tree_all["content"]))})


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
