"""Defect4J/SWE-bench 方法论的「测试执行」评测（升级路线⑦的真实裁判版）。

和 run_eval_harness.py（mock LLM、LLM 自判自）不同，这里用**真实单元测试**当裁判：

  每个 bug = 一个自包含 Java 类（Bug.java）+ 一份隐藏单测（TestBug.java）
  流程: agent 修 Bug.java → javac 编译 → java 跑测试 → 退出码 0 且打印 PASS = resolved
  指标: fail-to-pass %resolved（SWE-bench/Defect4J 的核心硬指标）

为什么不是完整 Defect4J 语料：真 Defect4J 需要 init.sh 下载几个 GB 的 commons-math
等仓库 + Maven + 多半要 JDK8，Windows/MSYS 上跑通是重活。这里用**同一套方法论**
（fail-to-pass、真实测试执行、按 Math/Lang 类别组织）做一个零依赖、可立即跑的
self-contained golden set。要接真语料，把 GOLDEN_BUGS 换成 defects4j checkout 即可。

三种模式:
  (默认)   校验 golden set（buggy 必挂、参考修复必过）+ mock 冒烟（证明裁判没被糊弄）
  --mock   只跑 mock agent（预期 %resolved=0，因为假 LLM 写不出真 Java）
  --real   真实 LLM 修 bug，2×2 消融（skills×compression），出真实 %resolved

--golden-v2（真 Defect4J Lang 语料，项目模式裁判）:
  题目来自 data/golden_v2/lang_v2.json（scripts/build_golden_v2.py 产出：
  真实 buggy 源码树 + 官方隐藏测试 + 官方 golden patch，每题建库时已验证
  buggy 必挂 / golden 必过）。agent 只拿 issue_text（官方失败堆栈+类名，
  SWE-bench 同口径）和 buggy 文件内容；裁判 = 修复文件写回 repo 树 →
  整树 javac(-encoding ISO-8859-1) → MethodRunner 单方法跑全部触发测试 →
  fail-to-pass。--real 时默认单格 s1c1（与 83% 那次 --quick 口径一致），
  --v2-full-2x2 才跑全消融。评测进程请设 ANTHROPIC_DISABLE_THINKING=1。

用法:
  python scripts/run_defects4j_eval.py            # 校验 + mock 冒烟
  python scripts/run_defects4j_eval.py --real     # 真实数字（读 .env 的 OPENAI key）
  python scripts/run_defects4j_eval.py --golden-v2 --mock          # v2 裁判冒烟
  ANTHROPIC_DISABLE_THINKING=1 python scripts/run_defects4j_eval.py --golden-v2 --real
"""
import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# ── Golden Set：自包含 Java bug（ASCII-only，对标 Defect4J Math/Lang 类别）──
# 每条: buggy 必须在 test 上 FAIL，golden（参考修复）必须 PASS —— 这就是 fail-to-pass。
# issue 是给 agent 看的「缺陷报告」，test 对 agent 隐藏（当裁判）。
GOLDEN_BUGS = [
    {
        "bug_id": "Math-intdiv-01",
        "category": "Math",
        "issue": ("Bug.div(int a, int b) 本应返回 a 除以 b 的实数商，"
                  "但整数除法把小数部分截断了（例如 div(5,2) 现在得到 2 而不是 2.5）。"
                  "请修复，保持类名 Bug 和方法签名 public static double div(int a, int b) 不变。"),
        "buggy": "public class Bug {\n    public static double div(int a, int b) { return a / b; }\n}\n",
        "golden": "public class Bug {\n    public static double div(int a, int b) { return (double) a / b; }\n}\n",
        "test": ("public class TestBug {\n  public static void main(String[] x){\n"
                 "    if(Math.abs(Bug.div(5,2)-2.5)>1e-9){System.out.println(\"FAIL\");System.exit(1);}\n"
                 "    if(Math.abs(Bug.div(-7,2)-(-3.5))>1e-9){System.out.println(\"FAIL2\");System.exit(2);}\n"
                 "    System.out.println(\"PASS\");\n  }\n}\n"),
    },
    {
        "bug_id": "Math-offbyone-02",
        "category": "Math",
        "issue": ("Bug.sumTo(int n) 应返回 1+2+...+n 的和，但循环边界写错，"
                  "少加了最后一个数 n（例如 sumTo(5) 现在得到 10 而不是 15）。"
                  "请修复，保持类名 Bug 和方法签名 public static int sumTo(int n) 不变。"),
        "buggy": "public class Bug {\n    public static int sumTo(int n) { int s=0; for(int i=1;i<n;i++){ s+=i; } return s; }\n}\n",
        "golden": "public class Bug {\n    public static int sumTo(int n) { int s=0; for(int i=1;i<=n;i++){ s+=i; } return s; }\n}\n",
        "test": ("public class TestBug {\n  public static void main(String[] x){\n"
                 "    if(Bug.sumTo(5)!=15){System.out.println(\"FAIL\");System.exit(1);}\n"
                 "    if(Bug.sumTo(1)!=1){System.out.println(\"FAIL2\");System.exit(2);}\n"
                 "    if(Bug.sumTo(100)!=5050){System.out.println(\"FAIL3\");System.exit(3);}\n"
                 "    System.out.println(\"PASS\");\n  }\n}\n"),
    },
    {
        "bug_id": "Math-average-03",
        "category": "Math",
        "issue": ("Bug.average(int[] a) 应返回数组元素的算术平均值（double），"
                  "但整数除法导致结果被截断（例如 average({1,2}) 现在得到 1.0 而不是 1.5）。"
                  "请修复，保持类名 Bug 和方法签名 public static double average(int[] a) 不变。"),
        "buggy": "public class Bug {\n    public static double average(int[] a) { int s=0; for(int v:a){ s+=v; } return s / a.length; }\n}\n",
        "golden": "public class Bug {\n    public static double average(int[] a) { int s=0; for(int v:a){ s+=v; } return (double) s / a.length; }\n}\n",
        "test": ("public class TestBug {\n  public static void main(String[] x){\n"
                 "    if(Math.abs(Bug.average(new int[]{1,2})-1.5)>1e-9){System.out.println(\"FAIL\");System.exit(1);}\n"
                 "    if(Math.abs(Bug.average(new int[]{2,4,6})-4.0)>1e-9){System.out.println(\"FAIL2\");System.exit(2);}\n"
                 "    System.out.println(\"PASS\");\n  }\n}\n"),
    },
    {
        "bug_id": "Lang-aioobe-04",
        "category": "Lang",
        "issue": ("Bug.safeGet(int[] arr, int i) 在索引越界时会抛 ArrayIndexOutOfBoundsException。"
                  "期望行为：越界时返回 -1，而不是抛异常；索引合法时正常返回 arr[i]。"
                  "请修复，保持类名 Bug 和方法签名 public static int safeGet(int[] arr, int i) 不变。"),
        "buggy": "public class Bug {\n    public static int safeGet(int[] arr, int i) { return arr[i]; }\n}\n",
        "golden": "public class Bug {\n    public static int safeGet(int[] arr, int i) { if(i<0||i>=arr.length){ return -1; } return arr[i]; }\n}\n",
        "test": ("public class TestBug {\n  public static void main(String[] x){\n"
                 "    int[] a={10,20,30};\n"
                 "    if(Bug.safeGet(a,1)!=20){System.out.println(\"FAIL\");System.exit(1);}\n"
                 "    if(Bug.safeGet(a,5)!=-1){System.out.println(\"FAIL2\");System.exit(2);}\n"
                 "    if(Bug.safeGet(a,-1)!=-1){System.out.println(\"FAIL3\");System.exit(3);}\n"
                 "    System.out.println(\"PASS\");\n  }\n}\n"),
    },
    {
        "bug_id": "Lang-strequals-05",
        "category": "Lang",
        "issue": ("Bug.isSame(String a, String b) 用 == 比较字符串，比的是引用而非内容，"
                  "导致内容相同但对象不同时返回 false。期望：内容相同返回 true。"
                  "请修复，保持类名 Bug 和方法签名 public static boolean isSame(String a, String b) 不变。"),
        "buggy": "public class Bug {\n    public static boolean isSame(String a, String b) { return a == b; }\n}\n",
        "golden": "public class Bug {\n    public static boolean isSame(String a, String b) { return a.equals(b); }\n}\n",
        "test": ("public class TestBug {\n  public static void main(String[] x){\n"
                 "    if(!Bug.isSame(new String(\"hi\"), new String(\"hi\"))){System.out.println(\"FAIL\");System.exit(1);}\n"
                 "    if(Bug.isSame(new String(\"a\"), new String(\"b\"))){System.out.println(\"FAIL2\");System.exit(2);}\n"
                 "    System.out.println(\"PASS\");\n  }\n}\n"),
    },
    {
        "bug_id": "Lang-npe-06",
        "category": "Lang",
        "issue": ("Bug.isEmpty(String s) 在 s 为 null 时抛 NullPointerException。"
                  "期望：null 视为空字符串返回 true；非 null 时按长度是否为 0 判断。"
                  "请修复，保持类名 Bug 和方法签名 public static boolean isEmpty(String s) 不变。"),
        "buggy": "public class Bug {\n    public static boolean isEmpty(String s) { return s.length() == 0; }\n}\n",
        "golden": "public class Bug {\n    public static boolean isEmpty(String s) { return s == null || s.length() == 0; }\n}\n",
        "test": ("public class TestBug {\n  public static void main(String[] x){\n"
                 "    if(!Bug.isEmpty(null)){System.out.println(\"FAIL\");System.exit(1);}\n"
                 "    if(!Bug.isEmpty(\"\")){System.out.println(\"FAIL2\");System.exit(2);}\n"
                 "    if(Bug.isEmpty(\"a\")){System.out.println(\"FAIL3\");System.exit(3);}\n"
                 "    System.out.println(\"PASS\");\n  }\n}\n"),
    },
]


# ── 真实测试执行裁判 ────────────────────────────────────────────

def compile_and_run(bug_src: str, test_src: str, timeout: int = 40) -> tuple:
    """javac 编译 + java 跑测试。返回 (status, detail)。

    status ∈ {"pass", "fail", "compile_error", "extract_error", "timeout"}
    """
    if not bug_src or "class" not in bug_src:
        return ("extract_error", "no java class in agent output")
    work = Path(tempfile.mkdtemp(prefix="d4j_"))
    try:
        (work / "Bug.java").write_text(bug_src, encoding="utf-8")
        (work / "TestBug.java").write_text(test_src, encoding="utf-8")
        cp = subprocess.run(
            ["javac", "-encoding", "UTF-8", "-d", str(work),
             str(work / "Bug.java"), str(work / "TestBug.java")],
            capture_output=True, text=True, timeout=timeout,
        )
        if cp.returncode != 0:
            return ("compile_error", (cp.stderr or "")[:600])
        run = subprocess.run(
            ["java", "-cp", str(work), "TestBug"],
            capture_output=True, text=True, timeout=timeout,
        )
        out = (run.stdout or "") + (run.stderr or "")
        if run.returncode == 0 and "PASS" in (run.stdout or ""):
            return ("pass", out[:300])
        return ("fail", out[:300])
    except subprocess.TimeoutExpired:
        return ("timeout", f">{timeout}s")
    except FileNotFoundError as e:
        return ("compile_error", f"javac/java not found: {e}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _unwrap_fix_text(text: str) -> str:
    """把 agent 输出解包成「真正的代码/补丁文本」。

    真实 LLM（qwen3.8-max）的修复输出常见三种壳，逐层剥：
      ① JSON dict：{"patch": "...", "fixed_code": "..."}（fixed_code 优先——
         完整代码比 diff 稳）。json.loads 顺带还原 \n 转义。
      ② 字面 \\n 两字符转义（字符串被 JSON 编码过两次）→ 手动还原。
      ③ ```json / 裸文本 → 原样。
    """
    if not text:
        return ""
    t = text.strip()
    # ```json 围栏里的 JSON
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", t)
    if m and ('"patch"' in m.group(1) or '"fixed_code"' in m.group(1)):
        t = m.group(1).strip()

    def _from_json(s: str):
        try:
            data = json.loads(s)
        except Exception:
            return None
        if isinstance(data, dict):
            fc = str(data.get("fixed_code") or "")
            pt = str(data.get("patch") or "")
            return fc or pt or None
        return None

    # ① 单层 JSON
    if t.startswith("{"):
        got = _from_json(t)
        if got:
            return got

    # ② 被 JSON 编码过的字符串（字面 \n / \" 转义、几乎没有真换行）。
    #    多重编码时朴素 replace 会把 \\n 错解成「反斜杠+换行」留下野 \，
    #    所以优先用 JSON 语义解码一层（\\→\、\"→"、\n→换行 一次到位）。
    if ("\\n" in t or '\\"' in t) and t.count("\n") <= 1:
        try:
            once = json.loads(f'"{t}"')
        except Exception:
            once = None
        if once is not None:
            s = once.strip()
            if s.startswith("{"):
                got = _from_json(s)
                if got:
                    return got
                return once  # 解开了但 JSON 残缺（如被截断）→ 交给下游尽力解析
            return once
        # 兜底：朴素替换（非 JSON 文本、纯代码带字面 \n 的情况）
        t2 = (t.replace("\\r\\n", "\n").replace("\\n", "\n")
               .replace("\\t", "\t").replace('\\"', '"'))
        if t2.strip().startswith("{"):
            got = _from_json(t2.strip())
            if got:
                return got
        return t2
    return t


def _looks_like_diff(text: str) -> bool:
    """是否为 unified diff（有 @@ hunk 头，或成对的 +/- 行）。"""
    if re.search(r"^@@ -\d+", text, re.M):
        return True
    plus = re.search(r"^\+(?!\+)", text, re.M)
    minus = re.search(r"^-(?!-)", text, re.M)
    return bool(plus and minus)


def _apply_unified_diff(base: str, diff: str) -> str:
    """把 unified diff 重放到 base 源码上，重建完整文件。

    支持多 hunk；hunk 行号与 base 对不上时返回空串（宁可判 extract_error
    也不给裁判喂错文件）。容忍模型吞掉上下文行的前导空格。
    """
    base_lines = base.split("\n")
    if base_lines and base_lines[-1] == "":
        base_lines.pop()
    out = []
    idx = 0
    in_hunk = False
    for line in diff.splitlines():
        m = re.match(r"^@@ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@", line)
        if m:
            start = int(m.group(1)) - 1
            if start < idx or start > len(base_lines):
                return ""
            out.extend(base_lines[idx:start])
            idx = start
            in_hunk = True
            continue
        if not in_hunk:
            continue  # ---/+++ 头、diff 前的散文，跳过
        if line.startswith("\\"):  # "\ No newline at end of file"
            continue
        if line.startswith("-"):
            idx += 1
        elif line.startswith("+"):
            out.append(line[1:])
        elif line.startswith(" "):
            out.append(line[1:])
            idx += 1
        else:
            out.append(line)  # 裸上下文行
            idx += 1
    out.extend(base_lines[idx:])
    return "\n".join(out) + "\n"


def extract_java(text: str, class_name: str = "Bug", base_src: str = "") -> str:
    """从 agent 输出里抽出可编译的 Java 类源码。

    先 _unwrap_fix_text 剥壳（JSON/转义），若是 diff 且有 base_src 就先重放
    成完整文件，再走「```java 围栏 → 裸 class」两级抽取。
    """
    if not text:
        return ""
    text = _unwrap_fix_text(text)
    if not text:
        return ""
    candidates = []
    if base_src and _looks_like_diff(text):
        applied = _apply_unified_diff(base_src, text)
        if applied:
            candidates.append(applied)
    candidates.append(text)
    for cand in candidates:
        # 1) ```java ... ``` 代码块
        for m in re.finditer(r"```(?:java)?\s*([\s\S]*?)```", cand):
            block = m.group(1)
            if f"class {class_name}" in block:
                return _trim_class(block, class_name)
        # 2) 裸 public class Bug { ... }（贪婪到最后一个匹配的右括号）
        m = re.search(rf"(public\s+)?class\s+{class_name}\b[\s\S]*", cand)
        if m:
            trimmed = _trim_class(m.group(0), class_name)
            if "{" in trimmed and "}" in trimmed:
                return trimmed
    return ""


def _trim_class(src: str, class_name: str) -> str:
    """从 class 声明起，按花括号配平截取完整类体。"""
    start = src.find(f"class {class_name}")
    if start < 0:
        return src
    # 回退到 class 前的修饰符（public 等）
    line_start = src.rfind("\n", 0, start)
    start = line_start + 1 if line_start >= 0 else 0
    depth = 0
    seen = False
    for i in range(start, len(src)):
        if src[i] == "{":
            depth += 1
            seen = True
        elif src[i] == "}":
            depth -= 1
            if seen and depth == 0:
                return src[start:i + 1]
    return src[start:]


# ── golden set 自检：buggy 必挂、golden 必过 ────────────────────

def validate_golden_set() -> bool:
    print("═══ 校验 golden set（fail-to-pass 前提）═══")
    ok = True
    for bug in GOLDEN_BUGS:
        s_bug, _ = compile_and_run(bug["buggy"], bug["test"])
        s_gold, _ = compile_and_run(bug["golden"], bug["test"])
        good = (s_bug == "fail" and s_gold == "pass")
        ok = ok and good
        print(f"  [{'OK ' if good else 'BAD'}] {bug['bug_id']:20} "
              f"buggy={s_bug} (want fail)  golden={s_gold} (want pass)")
    print(f"golden set: {'全部有效' if ok else '存在无效条目'}\n")
    return ok


# ── golden v2：真 Defect4J Lang 语料（项目模式裁判）──────────────
# 题目/仓库由 scripts/build_golden_v2.py 产出并逐题验证过（buggy 必挂、
# golden 必过）。这里只做评测：agent 修 buggy 文件 → 写回 repo 树 →
# 整树重编译 → MethodRunner 逐触发方法 fail-to-pass。

V2_JSON = ROOT / "data" / "golden_v2" / "lang_v2.json"
V2_TOOLS = ROOT / "data" / "golden_v2" / "tools"          # MethodRunner.class
_D4J_PROJ = ROOT / "data" / "defects4j" / "framework" / "projects"
V2_JUNIT = _D4J_PROJ / "lib" / "junit-4.12-hamcrest-1.3.jar"
V2_LANG_LIB = _D4J_PROJ / "Lang" / "lib"


def _v2_jars() -> list:
    jars = [str(V2_JUNIT)]
    for n in ("asm.jar", "cglib.jar", "commons-io.jar", "easymock.jar"):
        p = V2_LANG_LIB / n
        if p.exists():
            jars.append(str(p))
    return jars


def load_golden_v2(want: set = None) -> list:
    """lang_v2.json → bug dict 列表（与 GOLDEN_BUGS 同构 + repo 字段）。"""
    if not V2_JSON.exists():
        return []
    data = json.loads(V2_JSON.read_text(encoding="utf-8"))
    bugs = []
    for b in data.get("bugs", []):
        if not b.get("valid"):
            continue
        if want and b["bug_id"] not in want:
            continue
        repo = ROOT / b["repo_dir"]
        buggy_path = repo / b["buggy_file"]
        if not buggy_path.exists():
            print(f"  [warn] {b['bug_id']} buggy 文件缺失，跳过: {buggy_path}")
            continue
        bugs.append({
            "bug_id": b["bug_id"],
            "category": "Lang-v2",
            "issue": b["issue_text"],
            # 老源码是 ISO-8859-1（pom 里写明），按原编码读，写回时同编码
            "buggy": buggy_path.read_text(encoding="ISO-8859-1", errors="replace"),
            "repo": str(repo),
            "buggy_file": b["buggy_file"],
            "src_dir": b.get("src_dir", "src/main/java"),
            "triggers": list(b.get("trigger_methods") or []),
            "class_name": Path(b["buggy_file"]).stem,
            "gold_patch": b.get("gold_patch", ""),
        })
    return bugs


def judge_golden_v2(bug: dict, fixed_src: str) -> tuple:
    """项目模式裁判。返回 (status, detail)，status ∈ pass/fail/compile_error/
    extract_error/timeout。无论成败，结束时 repo 恢复 buggy 源码原状、
    判分产物（classes_judge）删除。"""
    if not fixed_src or "class" not in fixed_src:
        return ("extract_error", "no java class in agent output")
    repo = Path(bug["repo"])
    target = repo / bug["buggy_file"]
    if not target.exists():
        return ("extract_error", f"buggy file missing: {bug['buggy_file']}")
    if not bug["triggers"]:
        return ("extract_error", "no trigger methods")
    orig = target.read_bytes()
    judge_classes = repo / "classes_judge"
    argfile = repo / "_judge_srcs.txt"
    env = dict(os.environ)
    env["TZ"] = "America/Los_Angeles"
    try:
        # 修复文件写回 repo 树（老源码编码；非 Latin-1 字符 replace，注释无碍）
        target.write_bytes(fixed_src.encode("ISO-8859-1", errors="replace"))
        srcs = [str(p.relative_to(repo)).replace("\\", "/")
                for p in (repo / bug["src_dir"]).rglob("*.java")]
        if not srcs:
            return ("compile_error", f"no sources under {bug['src_dir']}")
        argfile.write_text("\n".join('"%s"' % s for s in srcs),
                           encoding="ascii", errors="replace")
        shutil.rmtree(judge_classes, ignore_errors=True)
        cp = subprocess.run(
            ["javac", "-nowarn", "-encoding", "ISO-8859-1",
             "-d", "classes_judge", "@_judge_srcs.txt"],
            cwd=str(repo), capture_output=True, text=True, timeout=600)
        if cp.returncode != 0:
            return ("compile_error", ((cp.stderr or "") + (cp.stdout or ""))[-600:])
        cpjar = ";".join([str(V2_TOOLS), "classes_judge", "test-classes"] + _v2_jars())
        fails = []
        for t in bug["triggers"]:
            cls, _, meth = t.partition("::")
            r = subprocess.run(
                ["java", "-Duser.timezone=America/Los_Angeles", "-cp", cpjar,
                 "MethodRunner", cls, meth],
                cwd=str(repo), capture_output=True, text=True, timeout=180, env=env)
            if r.returncode != 0:
                fails.append(f"{t}(exit={r.returncode}) {(r.stdout or '').strip()[-150:]}")
        if fails:
            return ("fail", "; ".join(fails)[:500])
        return ("pass", f"{len(bug['triggers'])} trigger methods all pass")
    except subprocess.TimeoutExpired:
        return ("timeout", "judge timeout (javac 600s / java 180s)")
    except FileNotFoundError as e:
        return ("compile_error", f"javac/java not found: {e}")
    finally:
        try:
            target.write_bytes(orig)
        except Exception as e:
            print(f"  [warn] 恢复 buggy 源码失败 {target}: {e}")
        shutil.rmtree(judge_classes, ignore_errors=True)
        argfile.unlink(missing_ok=True)


def validate_golden_v2(bugs: list, skip: bool = False) -> bool:
    """v2 自检：工具/jar 就位 + （非 skip 时）每题拿 buggy 原文走一遍裁判，
    预期 fail——证明仓库态没被污染、裁判链路活着。"""
    print("═══ 校验 golden v2（真 Defect4J Lang，项目模式裁判）═══")
    ok = True
    if not (V2_TOOLS / "MethodRunner.class").exists():
        print(f"  [BAD] MethodRunner 未编译: {V2_TOOLS}")
        ok = False
    if not V2_JUNIT.exists():
        print(f"  [BAD] junit jar 缺失: {V2_JUNIT}")
        ok = False
    if skip:
        print("  (--v2-skip-validate：跳过 buggy 必挂重验)")
        return ok
    for bug in bugs:
        s, d = judge_golden_v2(bug, bug["buggy"])
        good = (s == "fail")
        ok = ok and good
        print(f"  [{'OK ' if good else 'BAD'}] {bug['bug_id']:10} "
              f"buggy 态裁判={s} (want fail) {d[:80] if not good else ''}")
    print(f"golden v2: {'全部有效' if ok else '存在无效条目'}\n")
    return ok


async def _v2_preflight() -> bool:
    """真跑前 LLM 端点健康预检：DNS 解析 + 一次真实 llm_complete。
    不过就中止——DNS 故障窗里开跑会整轮烧出假 0% 脏报告（20261108 实证）。"""
    import socket
    from urllib.parse import urlparse
    base = os.environ.get("ANTHROPIC_BASE_URL", "")
    host = urlparse(base).hostname if base else ""
    if not host:
        print("[preflight] ANTHROPIC_BASE_URL 未设置，跳过预检")
        return True
    try:
        socket.getaddrinfo(host, 443)
    except OSError as e:
        print(f"[preflight][BAD] DNS 解析失败 {host}: {e}")
        return False
    try:
        from agent.llm_client import llm_complete
        txt = await llm_complete([{"role": "user", "content": "回复 OK 两个字母即可"}],
                                 max_tokens=16)
        print(f"[preflight] 端点健康：{host} 应答 {txt.strip()[:20]!r}")
        return True
    except Exception as e:
        print(f"[preflight][BAD] LLM 调用失败: {type(e).__name__}: {e}")
        return False


# ── agent 修复 → 真实测试裁判 ──────────────────────────────────

def _extract_java_v2(cand: str, bug: dict) -> str:
    """v2 专用抽取：repo 级大文件（500-3000 行）保真优先。

    与 extract_java 的区别：v1 的 _trim_class 从 class 声明行截取，会丢
    package/import 头（第二轮 10/10 compile_error 的主因之一：Lang-6 丢
    IOException、Lang-27 丢 BigDecimal）。

    第四轮又修三个抽取 bug（都是客观 harness 缺陷，不是给能力找补）：
      - class 名匹配必须锚定「行首声明形态」，否则命中散文里的提及
        （Lang-1/21：文件从散文/半截代码开始）；
      - diff 重放必须见 @@ hunk 头才走，无 @@ 时 _apply_unified_diff 会
        退化返回 base 原文（危险假成功）；
      - 围栏块优先：模型惯用 ```java 包整文件，围栏内容最干净；多围栏
        含同名类声明时取最长（完整文件 > 片段）。
    四级：a) @@ diff 重放 → b) 最长含声明围栏 → c) 裸完整文件切片
    （package/license 头起）→ d) 兜底 v1 老逻辑（调用方再 _restore_header）。
    """
    cand = _unwrap_fix_text(cand)
    if not cand:
        return ""
    cls = re.escape(bug["class_name"])
    # 行首声明形态（容忍缩进与修饰符），不匹配散文里的 "the class X ..."
    decl = (rf"(?:^|\n)[ \t]*(?:(?:public|final|abstract|strictfp)[ \t]+)*"
            rf"class[ \t]+{cls}\b")
    # a) 带 @@ 头的 unified diff → 重放到 buggy 原文（头/未改区天然保留）
    if re.search(r"^@@ -\d+", cand, re.M):
        applied = _apply_unified_diff(bug["buggy"], cand)
        if applied and re.search(rf"class\s+{cls}\b", applied):
            return applied
    # b) ```java 围栏：取含类声明的最长围栏
    best = ""
    for m in re.finditer(r"```(?:java)?\s*([\s\S]*?)```", cand):
        block = m.group(1)
        if re.search(decl, block) and len(block) > len(best):
            best = block
    if best:
        return best.strip() + "\n"
    # c) 裸完整文件：类声明前有 package 行或行首 license 注释 → 从头切片
    dm = re.search(decl, cand)
    if dm:
        pm = re.search(r"^\s*package\s+[\w.]+\s*;", cand, re.M)
        hm = re.search(r"^\s*/\*", cand, re.M)
        start = None
        if pm and pm.start() < dm.start():
            start = pm.start()
        elif hm and hm.start() < dm.start():
            start = hm.start()
        if start is not None:
            return cand[start:].strip() + "\n"
    # d) 兜底：v1 抽取（trim 到 class 体；调用方 _restore_header 补头）。
    #    无 @@ 头的 diff 样式文本绝不放进 v1 重放——_apply_unified_diff
    #    找不到 hunk 头会退化返回 base 原文（= 把 buggy 文件写回裁判，假判定）
    if _looks_like_diff(cand):
        return ""
    return extract_java(cand, bug["class_name"], base_src=bug["buggy"])


def _restore_header(extracted: str, buggy: str) -> str:
    """抽取结果丢了 import 头 → 从 buggy 原文补回。
    多余 import 在 Java 合法（顶多 warning），宁多勿缺。"""
    if not extracted:
        return extracted
    header_imports = []
    for line in buggy.split("\n"):
        s = line.strip()
        if s.startswith("import "):
            header_imports.append(s)
        elif s.startswith(("package ", "//", "/*", "*")) or not s:
            continue
        else:
            break  # 到声明区了，头部收集完
    missing = [h for h in header_imports if h not in extracted]
    if not missing:
        return extracted
    block = "\n".join(missing)
    pm = re.search(r"^\s*package\s+[\w.]+\s*;\s*$", extracted, re.M)
    if pm:
        return extracted[:pm.end()] + "\n\n" + block + "\n" + extracted[pm.end():]
    return block + "\n\n" + extracted


async def agent_resolve_v2(bug: dict, skills: bool, compression: bool,
                           run_ts: str, tag: str, mock: bool = False) -> dict:
    """golden v2 版 agent_resolve：整文件输入 → 项目模式裁判。"""
    import server
    session_id = f"d4j-{tag}-{bug['bug_id']}-{run_ts}"
    t0 = time.time()
    # 基建故障退避重试（≤3 次尝试，30/60s 退避；仍失败记 env_error 继续，不中止整轮）。
    # 两类都算基建故障：① pipeline 直接抛异常；② pipeline 内部吞掉 LLM 错误
    #   （DNS/超时只打日志，fixed_code/patch 双空返回）——20261108_122408 那轮
    #   整轮撞 DNS 故障窗，10 题全 extract_error 假 0%，就是②没被识别。
    # mock 模式不适用②（假 LLM 本来就常给不出 java），保持快速通道。
    r, last_err = None, ""
    for attempt in range(3):
        try:
            cand_r = await server._run_full_pipeline(
                code=bug["buggy"], language="java", session_id=session_id,
                description=bug["issue"],
                enable_skills=skills, enable_compression=compression,
            )
        except Exception as e:
            cand_r, last_err = None, f"{type(e).__name__}: {e}"[:200]
        if cand_r is not None:
            if mock or cand_r.get("fixed_code") or cand_r.get("patch"):
                r = cand_r
                break
            last_err = ("pipeline 空输出（fixed_code/patch 双空，"
                        "疑似 LLM 调用被静默吞错，查 DNS/端点）")
        if attempt < 2:
            wait = 30 * (attempt + 1)
            print(f"  [retry] {bug['bug_id']} 第 {attempt + 1}/3 次尝试失败"
                  f"（{last_err}），{wait}s 后重试")
            await asyncio.sleep(wait)
    if r is None:
        return {
            "bug_id": bug["bug_id"], "category": bug["category"],
            "resolved": False, "judge_status": "env_error",
            "detail": last_err, "duration_s": round(time.time() - t0, 2),
            "session_id": session_id,
        }
    extracted = ""
    # patch(diff) 优先：重放到 buggy 原文天然保真（完整文件+全部 import）；
    # fixed_code 全文件重写次之（repo 级大文件常被 max_tokens 截断）
    for cand in (r.get("patch"), r.get("fixed_code")):
        if cand:
            extracted = _extract_java_v2(cand, bug)
            if extracted:
                break
    extracted = _restore_header(extracted, bug["buggy"])
    if extracted:
        # 包声明守卫：模型偶尔吐掉 package 行 → 整树编译必挂，替它补回
        m = re.search(r"^\s*(package\s+[\w.]+\s*;)", bug["buggy"], re.M)
        if m and not re.search(r"^\s*package\s+", extracted, re.M):
            extracted = m.group(1) + "\n\n" + extracted
    status, detail = judge_golden_v2(bug, extracted)
    # 诊断注记：把「疑似截断/畸形」从普通 compile_error 里区分出来（如实报口径）
    if status not in ("pass",) and extracted:
        notes = []
        bal = extracted.count("{") - extracted.count("}")
        if bal != 0:
            notes.append(f"brace_balance={bal:+d} 疑似截断")
        if len(extracted) < 0.5 * len(bug["buggy"]):
            notes.append(f"len={len(extracted)}/{len(bug['buggy'])} 远短于原文")
        if notes:
            detail = "[" + "; ".join(notes) + "] " + (detail or "")
    # 硬判定回写（与自造集同一套接线：轨迹 + skill 效果归因）
    if status in ("pass", "fail", "compile_error", "timeout"):
        try:
            from agent.trajectory_store import TrajectoryStore
            comp = await server._init_components()
            TrajectoryStore().apply_hard_verdict(
                session_id, status, detail[:200],
                skill_manager=comp.get("skill_manager"),
            )
        except Exception as e:
            print(f"  [warn] hard_verdict 回写失败 {session_id}: {e}")
    return {
        "bug_id": bug["bug_id"],
        "category": bug["category"],
        "resolved": status == "pass",
        "judge_status": status,
        "detail": detail[:200],
        "duration_s": round(time.time() - t0, 2),
        "session_id": session_id,
    }


async def agent_resolve(bug: dict, skills: bool, compression: bool,
                        run_ts: str, tag: str) -> dict:
    import server
    session_id = f"d4j-{tag}-{bug['bug_id']}-{run_ts}"
    t0 = time.time()
    r = await server._run_full_pipeline(
        code=bug["buggy"], language="java", session_id=session_id,
        description=bug["issue"],
        enable_skills=skills, enable_compression=compression,
    )
    # fixed_code（完整代码）优先；失败再试 patch（diff，用 buggy 原文当 base 重放）
    extracted = ""
    for cand in (r.get("fixed_code"), r.get("patch")):
        if cand:
            extracted = extract_java(cand, "Bug", base_src=bug["buggy"])
            if extracted:
                break
    status, detail = compile_and_run(extracted, bug["test"])
    # ── 硬判定回写（效果闭环入口）：hard_verdict 写进轨迹文件 +
    # 对本次注入的 skill 做效果归因（pass→effective_hits / fail→failed_hits）。
    # 只回写真判定；extract_error/env_error 属于"没判成"，不污染轨迹。
    if status in ("pass", "fail", "compile_error", "timeout"):
        try:
            from agent.trajectory_store import TrajectoryStore
            comp = await server._init_components()
            TrajectoryStore().apply_hard_verdict(
                session_id, status, detail[:200],
                skill_manager=comp.get("skill_manager"),
            )
        except Exception as e:
            print(f"  [warn] hard_verdict 回写失败 {session_id}: {e}")
    return {
        "bug_id": bug["bug_id"],
        "category": bug["category"],
        "resolved": status == "pass",
        "judge_status": status,
        "detail": detail[:200],
        "duration_s": round(time.time() - t0, 2),
        "session_id": session_id,
    }


async def run_cell(skills: bool, compression: bool, mock: bool, run_ts: str,
                   bugs: list = None, v2: bool = False) -> dict:
    tag = f"s{int(skills)}c{int(compression)}{'m' if mock else ''}"
    print(f"\n── cell {tag} (skills={skills}, compression={compression}, "
          f"{'mock' if mock else 'real'}{', golden-v2' if v2 else ''}) ──")
    results = []
    for bug in (bugs if bugs is not None else GOLDEN_BUGS):
        res = await (agent_resolve_v2(bug, skills, compression, run_ts, tag,
                                      mock=mock)
                     if v2 else agent_resolve(bug, skills, compression, run_ts, tag))
        results.append(res)
        print(f"  {bug['bug_id']:20} → {res['judge_status']:14} "
              f"resolved={res['resolved']} ({res['duration_s']}s)")
    resolved = sum(1 for r in results if r["resolved"])
    return {
        "cell": tag, "skills": skills, "compression": compression, "mock": mock,
        "resolved": resolved, "total": len(results),
        "resolved_rate": round(resolved / len(results), 3),
        "by_status": _count_status(results),
        "results": results,
    }


def _count_status(results):
    d = {}
    for r in results:
        d[r["judge_status"]] = d.get(r["judge_status"], 0) + 1
    return d


def write_report(mode, cells, golden_ok, run_ts, bugs: list = None):
    bugs = bugs if bugs is not None else GOLDEN_BUGS
    out_dir = ROOT / "data" / "benchmark"
    out_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "benchmark": "defects4j-style-testexec",
        "mode": mode, "generated_at": datetime.now().isoformat(),
        "golden_set_valid": golden_ok,
        "judge": "real javac compile + java test execution (fail-to-pass)",
        "golden_bugs": [{"bug_id": b["bug_id"], "category": b["category"],
                         "issue": b["issue"]} for b in bugs],
        "cells": cells,
    }
    jp = out_dir / f"d4j_eval_{run_ts}.json"
    jp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    md = [f"# Defect4J 风格 测试执行评测（{mode}）", "",
          f"- 生成: {report['generated_at']}",
          f"- 裁判: 真实 javac 编译 + java 跑测试（fail-to-pass），非 LLM 自判",
          f"- golden set 校验: {'通过' if golden_ok else '失败'}",
          f"- bug 数: {len(bugs)}（Math/Lang 类别，对标 Defect4J）", "",
          "| cell | skills | compression | mock | %resolved | resolved/total | 裁判状态分布 |",
          "|------|--------|-------------|------|-----------|----------------|-------------|"]
    for c in cells:
        md.append(f"| {c['cell']} | {'✓' if c['skills'] else '✗'} | "
                  f"{'✓' if c['compression'] else '✗'} | {'✓' if c['mock'] else '✗'} | "
                  f"{c['resolved_rate']:.0%} | {c['resolved']}/{c['total']} | "
                  f"{json.dumps(c['by_status'], ensure_ascii=False)} |")
    md += ["", "## 每个 bug 明细", ""]
    for c in cells:
        md.append(f"### cell {c['cell']}")
        for r in c["results"]:
            md.append(f"- {r['bug_id']} [{r['category']}]: {r['judge_status']} "
                      f"resolved={r['resolved']}")
            if r["judge_status"] not in ("pass",) and r["detail"]:
                md.append(f"    detail: {r['detail'][:160]}")
        md.append("")
    mp = out_dir / f"d4j_eval_{run_ts}.md"
    mp.write_text("\n".join(md), encoding="utf-8")
    return jp, mp


def write_report_v2(mode, cells, golden_ok, run_ts, bugs):
    """golden v2 专用报告：真语料口径说明写死在报告头，防止和自造集混读。"""
    out_dir = ROOT / "data" / "benchmark"
    out_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "benchmark": "defects4j-real-lang-golden-v2",
        "mode": mode, "generated_at": datetime.now().isoformat(),
        "golden_set_valid": golden_ok,
        "judge": ("project-mode: fixed file written back to repo tree → full-tree "
                  "javac (ISO-8859-1) → MethodRunner per trigger method "
                  "(fail-to-pass, TZ=America/Los_Angeles)"),
        "corpus": ("real Defect4J Lang bugs (codeload tarball @ buggy sha, official "
                   "test.patch implanted, verified buggy-fail/golden-pass at build time)"),
        "agent_input": ("issue_text (official trigger-test failure stack + modified "
                        "class name; SWE-bench issues likewise carry logs) + buggy "
                        "file content; hidden tests NOT shown to agent"),
        "golden_bugs": [{"bug_id": b["bug_id"], "buggy_file": b["buggy_file"],
                         "triggers": b["triggers"]} for b in bugs],
        "cells": cells,
    }
    jp = out_dir / f"d4j_v2_eval_{run_ts}.json"
    jp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    md = ["# 真 Defect4J Lang 语料评测（golden v2）", "",
          f"- 生成: {report['generated_at']}  模式: {mode}",
          "- 语料: **真实 Defect4J Lang bug**（codeload 按 buggy sha 下源码树、"
          "官方 test.patch 植入隐藏测试；建库时逐题验证 buggy 必挂 / golden 必过）",
          "- 裁判: 项目模式——修复文件写回 repo 树 → 整树 javac(ISO-8859-1) → "
          "MethodRunner 单方法跑全部触发测试 → fail-to-pass（TZ=America/Los_Angeles）",
          "- agent 输入: issue_text（官方失败堆栈+类名，SWE-bench 同口径）+ buggy 文件全文；"
          "**隐藏测试不给 agent**",
          f"- v2 建库校验: {'通过' if golden_ok else '失败'}", "",
          "**口径区别（别和自造集 83% 混排）**：自造 golden set 是 6 道单文件教学题"
          "（Bug.java + main() 断言裁判）；本表是真仓库、真 JUnit 触发测试、整树编译。"
          "外部锚点：SWE-bench-java 91 题上 SWE-agent+GPT-4o 仅 6.59%——真语料数字"
          "显著低于自造集是预期内的，低不丢人，如实报。", "",
          "| cell | skills | compression | mock | %resolved | resolved/total | 裁判状态分布 |",
          "|------|--------|-------------|------|-----------|----------------|-------------|"]
    for c in cells:
        md.append(f"| {c['cell']} | {'✓' if c['skills'] else '✗'} | "
                  f"{'✓' if c['compression'] else '✗'} | {'✓' if c['mock'] else '✗'} | "
                  f"{c['resolved_rate']:.0%} | {c['resolved']}/{c['total']} | "
                  f"{json.dumps(c['by_status'], ensure_ascii=False)} |")
    md += ["", "## 每题明细", ""]
    for c in cells:
        md.append(f"### cell {c['cell']}")
        for r in c["results"]:
            md.append(f"- {r['bug_id']}: {r['judge_status']} resolved={r['resolved']} "
                      f"({r['duration_s']}s)")
            if r["judge_status"] != "pass" and r["detail"]:
                md.append(f"    detail: {r['detail'][:160]}")
        md.append("")
    mp = out_dir / f"d4j_v2_eval_{run_ts}.md"
    mp.write_text("\n".join(md), encoding="utf-8")
    return jp, mp


async def main():
    ap = argparse.ArgumentParser(description="Defect4J 风格测试执行评测")
    ap.add_argument("--mock", action="store_true", help="只跑 mock agent（预期 0% resolved，证明裁判真实）")
    ap.add_argument("--real", action="store_true", help="真实 LLM 修 bug，2×2 消融，出真实 %%resolved")
    ap.add_argument("--quick", action="store_true",
                    help="配合 --real：只跑 s1c1 单格（6 bug）快速出头衔 %%resolved。"
                         "推理模型（qwen3.8-max）每次调用 ~76s，全量 2×2 要数小时，"
                         "quick 约 1 小时。golden bug 偏简单，消融对 %%resolved 影响小，"
                         "单格足以给出「真实测试执行下的修复率」这一头条数字。")
    ap.add_argument("--bugs", default="",
                    help="逗号分隔 bug_id 子集，只跑这些 bug（如 Math-intdiv-01,Lang-npe-06）。"
                         "缺省 = 全量 GOLDEN_BUGS（默认行为不变）。消融实验用它切学习/测试集。"
                         "--golden-v2 下用 Lang-<id> 形式（如 Lang-1,Lang-12）。")
    ap.add_argument("--golden-v2", action="store_true",
                    help="切换到真 Defect4J Lang 语料（data/golden_v2/lang_v2.json）+"
                         "项目模式裁判（整树编译+MethodRunner fail-to-pass）。"
                         "缺省行为完全不变。")
    ap.add_argument("--v2-skip-validate", action="store_true",
                    help="配合 --golden-v2：跳过开跑前的 buggy 必挂重验（省 ~2-3 分钟）")
    ap.add_argument("--v2-full-2x2", action="store_true",
                    help="配合 --golden-v2 --real：跑全量 2×2 消融（缺省只跑 s1c1 单格，"
                         "与自造集 83%% 的 --quick 口径一致）")
    args = ap.parse_args()

    v2 = args.golden_v2
    # --bugs 子集过滤：未知 id 直接报错退出，防止拼错 id 静默跑成全量
    if v2:
        want = ({s.strip() for s in args.bugs.split(",") if s.strip()}
                if args.bugs.strip() else None)
        golden = load_golden_v2(want)
        if want:
            got = {b["bug_id"] for b in golden}
            unknown = sorted(want - got)
            if unknown:
                ap.error(f"--bugs 含无效/未建库 bug_id: {unknown}（可用: {sorted(got)}）")
        if not golden:
            ap.error(f"golden v2 无有效题目（{V2_JSON} 不存在或无 valid 条目；"
                     "先跑 python scripts/build_golden_v2.py）")
    else:
        golden = GOLDEN_BUGS
        if args.bugs.strip():
            want = {s.strip() for s in args.bugs.split(",") if s.strip()}
            known = {b["bug_id"] for b in GOLDEN_BUGS}
            unknown = sorted(want - known)
            if unknown:
                ap.error(f"--bugs 含未知 bug_id: {unknown}（可选: {sorted(known)}）")
            golden = [b for b in GOLDEN_BUGS if b["bug_id"] in want]

    run_ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    if v2:
        golden_ok = validate_golden_v2(golden, skip=args.v2_skip_validate)
    else:
        golden_ok = validate_golden_set()
    if not golden_ok:
        print("[WARN] golden set 有无效条目，结果仅供参考")

    # 复用 run_eval_harness 的 mock/tracing 补丁
    import run_eval_harness as H
    tracer = H.Tracer()

    cells = []
    if args.real:
        import server

        # v2 真跑先预检端点：DNS 故障窗里开跑 = 整轮假 0% 脏报告（20261108 实证）
        if v2 and not await _v2_preflight():
            print("[ABORT] LLM 端点预检失败，本轮真跑不启动。等网络恢复后重跑。")
            return

        # 让 s1c1 的两条消融轴真正生效（与 run_eval_harness.main 同一套理由）：
        # ① 压缩窗口收紧：默认 6000 在小评测里永远不触发
        #    （override 后 available=200 tokens，触发线≈160，3+ 条消息即压）
        # ② 种一条 user 作用域 eval 技能：内置技能全是 main 作用域，不参与
        #    预分配 → 不种则 s1 的技能注入恒为 0。
        #    必须在 _init_components 之前种（skill_assignments 只在 init 时缓存一次）。
        server._COMPRESSION_WINDOW = 2200
        server._COMPRESSION_MIN_KEEP = 2
        skill_mgr = await H.seed_eval_skill()
        restore = H.install(tracer, mock=False)
        # --quick：只跑 s1c1 单格出头衔数字；否则全量 2×2 消融
        # golden v2：默认单格 s1c1（与 83% 的 --quick 口径一致），--v2-full-2x2 才全消融
        single = args.quick or (v2 and not args.v2_full_2x2)
        cell_configs = ([(True, True)] if single
                        else [(True, True), (True, False), (False, True), (False, False)])
        try:
            # 预热：一次性初始化（Redis 探测等 ~1min）不计入第一个 bug 的耗时
            await server._init_components()
            for skills, compression in cell_configs:
                cells.append(await run_cell(skills, compression, False, run_ts,
                                            bugs=golden, v2=v2))
        finally:
            restore()
            H.cleanup_eval_skill(skill_mgr)
        mode = ("real-v2" if v2 else "real-quick" if args.quick else "real")
    else:
        # 默认/--mock：mock agent 冒烟，证明裁判不会被假 LLM 糊弄（预期 0%）
        restore = H.install(tracer, mock=True)
        try:
            cells.append(await run_cell(True, True, True, run_ts, bugs=golden, v2=v2))
        finally:
            restore()
        mode = "mock-v2" if v2 else "mock"

    jp, mp = (write_report_v2(mode, cells, golden_ok, run_ts, golden) if v2
              else write_report(mode, cells, golden_ok, run_ts, bugs=golden))
    print(f"\n═══ 完成（{mode}）═══")
    print(f"JSON: {jp}")
    print(f"MD  : {mp}")
    print(f"\n{'cell':10} {'%resolved':>10} {'resolved':>10}  裁判状态分布")
    for c in cells:
        print(f"{c['cell']:10} {c['resolved_rate']:>10.0%} "
              f"{c['resolved']}/{c['total']:>7}  {json.dumps(c['by_status'], ensure_ascii=False)}")
    if mode == "mock":
        print("\n注: mock 模式预期 %resolved=0（假 LLM 写不出真 Java）——"
              "这恰恰证明裁判是真实测试执行，没被糊弄。要真实数字跑 --real。")


if __name__ == "__main__":
    asyncio.run(main())
