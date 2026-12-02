"""离线单测：extract_java 对 qwen3.8-max 真实输出形状的解析 + 真 javac 裁判。

形状来源：data/trajectories/d4j-s1c1-Math-intdiv-01-timing_*.json 里
code-fixer 的真实报告（JSON: patch=unified diff, fixed_code=完整类）。
不调 API，只测解析 + 编译执行。全过 = 可以放行 --real --quick。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import run_defects4j_eval as D

BUG = D.GOLDEN_BUGS[0]  # Math-intdiv-01

# ── qwen 真实输出的等价重建（与轨迹里的 fixer 报告同构）──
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
FIXED = ("public class Bug {\n"
         "    public static double div(int a, int b) {\n"
         "        if (b == 0) {\n"
         "            throw new ArithmeticException(\"/ by zero\");\n"
         "        }\n"
         "        return (double) a / b;\n"
         "    }\n"
         "}\n")
REPORT_JSON = json.dumps({"patch": DIFF, "fixed_code": FIXED}, ensure_ascii=False)

CASES = [
    # (名字, 喂给 extract_java 的文本, 期望编译裁判 pass?)
    ("1 JSON报告(fixed_code+patch)", REPORT_JSON, True),
    ("2 JSON报告(只有patch/diff)", json.dumps({"patch": DIFF}), True),
    ("3 双重编码(字面\\n)", json.dumps(REPORT_JSON)[1:-1], True),
    ("4 裸diff文本", DIFF, True),
    ("5 散文+```java围栏", f"修复如下：\n```java\n{FIXED}```\n以上。", True),
    ("6 散文+裸类", f"好的，完整代码：\n{FIXED}", True),
    ("7 旧截断残片(应失败不崩溃)", REPORT_JSON[:200], False),
    ("8 空串", "", False),
    ("9 纯散文无代码", "我认为应该把整数除法改成浮点除法。", False),
]


def main():
    ok = True
    for name, text, want_pass in CASES:
        extracted = D.extract_java(text, "Bug", base_src=BUG["buggy"])
        status, detail = D.compile_and_run(extracted, BUG["test"]) if extracted else ("extract_error", "empty")
        got_pass = (status == "pass")
        good = (got_pass == want_pass)
        ok = ok and good
        print(f"[{'OK ' if good else 'BAD'}] {name:32} judge={status:14} "
              f"want_pass={want_pass} got_pass={got_pass}")
        if not good:
            print(f"      detail: {detail[:150]}")
            if extracted:
                print(f"      extracted[:150]: {extracted[:150]!r}")
    print("\n=== ALL PASS ===" if ok else "\n=== HAS FAILURES ===")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
