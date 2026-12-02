"""
Executable Skill 原型离线测试 — 真 javac/java, 不调 LLM, 不碰管线
=================================================================

跑法: python scripts/test_executable_skill.py   (需要 javac/java 在 PATH)

覆盖任务书四条 + 加餐:
  ① 正确修复 + check 全过 → passed=True
  ② 错误修复 → check 抓住 → passed=False
  ③ skill 无 check 块 → passed=None + "no checks" 明确语义（绝不默认通过）
  ④ 死循环 check → 超时兜底不卡死
  加餐: ```java 围栏自动剥 / 普通 java 示例块不误抓 / 语法错→compile_error /
        check 类名撞源码类名→extract_error 拒绝落盘

加载方式说明: 用 importlib 按文件路径直接加载 agent/skills/executable.py,
不走 `from agent.skills import ...`——后者会触发包 __init__.py 拉起整个
manager/persistence 依赖链。按路径加载能跑通, 本身就证明原型零耦合。
"""

import importlib.util
import sys
import time
from pathlib import Path

# Windows 控制台默认 GBK, 中文测试名会打成一团; 统一切 UTF-8
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
MOD_PATH = ROOT / "agent" / "skills" / "executable.py"

spec = importlib.util.spec_from_file_location("executable_skill_proto", MOD_PATH)
exe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exe)

# ── 夹具: 一条"整数除法精度丢失"skill, 带 2 个 check 块 + 1 个普通示例块 ──

SKILL_BODY = """---
name: induced-divide-by-zero
scope: draft
---

# 整数除法精度丢失

根因一句话: 整数除法导致精度丢失, div(5,2) 返回 2.0 而非 2.5。

## 修复示例（普通 java 块, 不应被 parse_checks 抓走）

```java
// before
return a / b;
// after
return (double) a / b;
```

## 可运行验证

```check
public class CheckDivBasic {
    public static void main(String[] args) {
        if (Divider.div(5, 2) != 2.5) System.exit(1);
        if (Divider.div(4, 2) != 2.0) System.exit(2);
        if (Divider.div(-9, 2) != -4.5) System.exit(3);
    }
}
```

```check java
public class CheckDivZero {
    public static void main(String[] args) {
        try {
            Divider.div(1, 0);
            System.exit(1); // 除零必须抛异常, 静默返回就是挂
        } catch (IllegalArgumentException expected) {
            // ok
        }
    }
}
```
"""

FIX_CORRECT = """public class Divider {
    public static double div(int a, int b) {
        if (b == 0) throw new IllegalArgumentException("b == 0");
        return (double) a / b;
    }
}"""

FIX_WRONG_INT_DIV = """public class Divider {
    public static double div(int a, int b) {
        if (b == 0) throw new IllegalArgumentException("b == 0");
        return a / b; // 老毛病: 整数除法先截断再转 double
    }
}"""

FIX_WRONG_NO_GUARD = """public class Divider {
    public static double div(int a, int b) {
        return (double) a / b; // 精度对了, 但除零没防: b=0 时静默返回 Infinity 不抛异常
    }
}"""

FIX_SYNTAX_ERROR = """public class Divider {
    public static double div(int a, int b) {
        return (double) a / b   // 少分号
    }
}"""

LOOP_CHECK = """public class CheckLoop {
    public static void main(String[] args) {
        while (true) { } // 死循环, 靠超时兜底
    }
}"""

FAILURES = []


def case(name):
    def deco(fn):
        try:
            fn()
            print(f"  [PASS] {name}")
        except AssertionError as e:
            FAILURES.append((name, str(e)))
            print(f"  [FAIL] {name}\n         {e}")
        except Exception as e:  # 测试自身炸了也如实报, 不美化
            FAILURES.append((name, f"EXCEPTION {type(e).__name__}: {e}"))
            print(f"  [ERROR] {name}\n         {type(e).__name__}: {e}")
        return fn
    return deco


# ① 正确修复 + check 全过
@case("① 正确修复 → 2 个 check 全过, passed=True")
def t1():
    r = exe.run_checks(FIX_CORRECT, exe.parse_checks(SKILL_BODY), timeout_s=30)
    assert r["passed"] is True, f"expect passed=True, got {r}"
    assert r["total"] == 2, f"expect total=2, got {r['total']}"
    assert [x["status"] for x in r["results"]] == ["pass", "pass"], r["results"]


# ② 错误修复 → check 抓住
@case("②a 整数除法错修 → CheckDivBasic 抓住, passed=False")
def t2a():
    r = exe.run_checks(FIX_WRONG_INT_DIV, exe.parse_checks(SKILL_BODY), timeout_s=30)
    assert r["passed"] is False, f"expect passed=False, got {r}"
    assert r["results"][0]["status"] == "fail", r["results"][0]
    assert r["results"][0]["exit_code"] == 1, f"div(5,2)!=2.5 应 exit(1): {r['results'][0]}"


@case("②b 除零没防的错修 → 静默返回 Infinity 不抛 → CheckDivZero 的 exit(1) 抓住")
def t2b():
    r = exe.run_checks(FIX_WRONG_NO_GUARD, exe.parse_checks(SKILL_BODY), timeout_s=30)
    assert r["passed"] is False, f"expect passed=False, got {r}"
    zero_check = r["results"][1]
    assert zero_check["status"] == "fail", zero_check
    # double 除零不抛异常（返回 Infinity）→ 走到 System.exit(1) 那条路
    assert zero_check.get("exit_code") == 1, f"应被 exit(1) 抓住: {zero_check}"


# ③ 无 check 块 → 明确"没判"语义
@case("③ 无 check 块的 skill → passed=None + detail=no checks, 绝不默认通过")
def t3():
    body = "---\nname: text-only\n---\n\n# 纯文本 skill\n\n只有指导, 没有验证代码。\n"
    checks = exe.parse_checks(body)
    assert checks == [], f"expect no checks parsed, got {checks}"
    r = exe.run_checks(FIX_CORRECT, checks, timeout_s=30)
    assert r["passed"] is None, f"passed 必须是 None(没判), 不许是 True/False: {r}"
    assert "no checks" in r.get("detail", ""), r
    assert r["total"] == 0, r


# ④ 死循环 check → 超时兜底
@case("④ 死循环 check → timeout 状态兜底, 不卡死 (timeout_s=3)")
def t4():
    t0 = time.time()
    r = exe.run_checks(FIX_CORRECT, [LOOP_CHECK], timeout_s=3)
    elapsed = time.time() - t0
    assert r["passed"] is False, f"expect passed=False, got {r}"
    assert r["results"][0]["status"] == "timeout", r["results"][0]
    assert elapsed < 30, f"超时兜底失效? 耗时 {elapsed:.1f}s"
    print(f"         (实际耗时 {elapsed:.1f}s, 含 java 进程被杀)")


# ── 加餐 ──

@case("⑤ parse_checks: 只抓 ```check 块, 普通 ```java 示例块不误抓, 附加文字(```check java)也认")
def t5():
    checks = exe.parse_checks(SKILL_BODY)
    assert len(checks) == 2, f"expect 2 check blocks, got {len(checks)}: {checks}"
    assert all(c.startswith("public class Check") for c in checks), checks
    assert not any("before" in c for c in checks), "普通 java 示例块被抓进来了"
    assert all("```" not in c for c in checks), "围栏没剥干净"


@case("⑥ source_code 带 ```java 围栏 → 自动剥, 照样 pass (与硬裁判约定一致)")
def t6():
    fenced = "```java\n" + FIX_CORRECT + "\n```"
    r = exe.verify_skill(SKILL_BODY, fenced, timeout_s=30)
    assert r["passed"] is True, f"expect passed=True, got {r}"


@case("⑦ 源码语法错 → compile_error 状态 (不算 fail, 语义与硬裁判对齐)")
def t7():
    r = exe.run_checks(FIX_SYNTAX_ERROR, exe.parse_checks(SKILL_BODY), timeout_s=30)
    assert r["passed"] is False, r
    assert all(x["status"] == "compile_error" for x in r["results"]), r["results"]
    # javac 报错文案跟 locale 走（英文 "';' expected" / 中文 "需要';'"）,
    # 断言只挑与语言无关的证据: 出错文件名在 detail 里
    assert "Divider.java" in (r["results"][0].get("detail") or ""), r["results"][0]


@case("⑧ check 类名撞源码类名 → extract_error 拒绝落盘 (防互相覆盖)")
def t8():
    clash = "public class Divider { public static void main(String[] a) {} }"
    r = exe.run_checks(FIX_CORRECT, [clash], timeout_s=30)
    assert r["passed"] is False, r
    assert r["results"][0]["status"] == "extract_error", r["results"][0]


@case("⑨ check 直接带围栏传入 run_checks → 也自动剥 (防御性一致)")
def t9():
    fenced_check = "```check\n" + "public class CheckFenced {\n" \
        "    public static void main(String[] a) {\n" \
        "        if (Divider.div(5, 2) != 2.5) System.exit(1);\n" \
        "    }\n}\n```"
    r = exe.run_checks(FIX_CORRECT, [fenced_check], timeout_s=30)
    assert r["passed"] is True, f"expect passed=True, got {r}"


def main():
    print(f"Executable Skill 原型测试 (真 javac/java)\n模块: {MOD_PATH}\n")
    print(f"\n{'=' * 60}")
    total = 10
    print(f"结果: {total - len(FAILURES)}/{total} 通过")
    if FAILURES:
        print("\n失败明细 (原样输出):")
        for name, msg in FAILURES:
            print(f"  - {name}\n    {msg}")
        sys.exit(1)
    print("全部通过 ✓")
    sys.exit(0)


if __name__ == "__main__":
    main()
