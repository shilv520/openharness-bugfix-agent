"""
Executable Skill 原型 — ```check 块解析 + 真编译真跑验证候选修复
================================================================

设计文档: reademe/可执行Skill设计.md（格式取舍 / 执行时机 / 沙箱 / 生命周期）

**零耦合**: 只用标准库, 不 import 项目内任何模块（manager/server/code_extract 都不碰）,
拷走单文件即可运行。接入管线是后续任务, 本文件刻意保持独立。

约定与 MCP 硬裁判 (mcp_server._judge_java_sync) 对齐, 成熟做法直接复制:
  - check 块 = 含 main 方法的完整 Java 类, 类名任意
    （正则识别 class 名, 按 Java 规范落盘为 <类名>.java）
  - javac 真编译 + java 真运行, 退出码 0 = 过, 非 0 = 挂, 不是 LLM 自判
  - 输入自动剥 ``` 围栏
  - 状态语义: pass / fail / compile_error / timeout / extract_error / env_error
  - 临时目录 tempfile.mkdtemp, 用完 finally rmtree; stdout/stderr 截断防爆

与硬裁判的差异（原型简化, 见设计文档"诚实边界"）:
  - 不做 diff 重放 / 方法嫁接: source_code 必须是完整类
    （管线里可借 agent.code_extract, 这里为保持零依赖不带）
  - 逐个 check 独立临时目录、独立编译: 慢一点, 但一个 check 编译挂
    不连坐其它 check, 结果互相隔离

无 check 块 → {"passed": None, "detail": "no checks"}: 明确"没判",
绝不默认通过（和硬裁判"env_error/diff_input 不污染回写"是同一个原则）。
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

__all__ = ["parse_checks", "run_checks", "verify_skill"]

# ```check 围栏块: 起始行允许 ```check 后带附加文字（如 ```check java）,
# 非贪婪匹配到下一个 ``` 为止。正文里普通 ```java 示例块不会被误抓。
_CHECK_FENCE_RE = re.compile(r"^```check[^\n]*\n(.*?)^```", re.DOTALL | re.MULTILINE)

# 与硬裁判同款类名识别（含 public/abstract 前缀容忍）
_CLASS_RE = re.compile(r"\b(?:public\s+)?(?:abstract\s+)?class\s+(\w+)")

DEFAULT_TIMEOUT_S = 30


def _strip_fence(code: str) -> str:
    """剥掉整体包裹的 ``` 围栏（```java / ``` 都认）。与硬裁判约定一致。"""
    text = (code or "").strip()
    if not text.startswith("```"):
        return text
    lines = text.splitlines()
    if lines and lines[0].strip().startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _class_name(code: str) -> Optional[str]:
    m = _CLASS_RE.search(code or "")
    return m.group(1) if m else None


def parse_checks(skill_body: str) -> List[str]:
    """从 skill 正文提取所有 ```check 可运行块（当前只支持 Java）。

    - 返回块内代码（不含围栏）, 按正文出现顺序
    - 空块丢弃; 普通 ```java 示例块不算 check
    - 无 check 块返回 []（调用方用 run_checks 会得到 passed=None 的明确语义）
    """
    blocks = _CHECK_FENCE_RE.findall(skill_body or "")
    return [b.strip() for b in blocks if b.strip()]


def _run_one_check(source_code: str, src_name: Optional[str],
                   check_code: str, index: int, timeout_s: int) -> Dict:
    """单个 check: 写盘临时目录 → javac 一起编 → java 跑 check 的 main → 退出码说话。"""
    base = {"check_index": index, "class": None}
    if not src_name:
        return {**base, "status": "extract_error",
                "detail": "source_code 里找不到 class 声明（原型要求完整类, 不收 diff/方法片段）"}
    check_name = _class_name(check_code)
    if not check_name:
        return {**base, "status": "extract_error",
                "detail": "check 块里找不到 class 声明（约定: 含 main 方法的完整 Java 类）"}
    if check_name == src_name:
        return {**base, "class": check_name, "status": "extract_error",
                "detail": f"check 类名 {check_name} 与被测源码类名相同, 落盘会互相覆盖, 请改名"}

    work = Path(tempfile.mkdtemp(prefix="skill_check_"))
    try:
        (work / f"{src_name}.java").write_text(source_code, encoding="utf-8")
        (work / f"{check_name}.java").write_text(check_code, encoding="utf-8")
        cp = subprocess.run(
            ["javac", "-encoding", "UTF-8", "-d", str(work),
             str(work / f"{src_name}.java"), str(work / f"{check_name}.java")],
            capture_output=True, text=True, timeout=timeout_s,
        )
        if cp.returncode != 0:
            return {**base, "class": check_name, "status": "compile_error",
                    "detail": (cp.stderr or "")[:800]}
        run = subprocess.run(
            ["java", "-cp", str(work), check_name],
            capture_output=True, text=True, timeout=timeout_s,
        )
        return {**base, "class": check_name,
                "status": "pass" if run.returncode == 0 else "fail",
                "exit_code": run.returncode,
                "stdout": (run.stdout or "")[:400],
                "stderr": (run.stderr or "")[:400]}
    except subprocess.TimeoutExpired:
        return {**base, "class": check_name, "status": "timeout",
                "detail": f">{timeout_s}s（javac 或 java 超时, 进程已杀）"}
    except FileNotFoundError as e:
        return {**base, "class": check_name, "status": "env_error",
                "detail": f"javac/java 不在 PATH: {e}"}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def run_checks(source_code: str, checks: List[str], timeout_s: int = DEFAULT_TIMEOUT_S) -> Dict:
    """用 skill 携带的 check 块验证候选修复代码。

    返回:
      {"passed": bool, "total": n, "results": [...], "passed_count": k}
        - results 每项: {check_index, class, status, exit_code?, stdout?, stderr?, detail?}
        - 全部 check status=="pass" 才 passed=True
      无 check 块 → {"passed": None, "total": 0, "results": [], "detail": "no checks"}
        - None 是明确语义: "没判", 不是通过也不是挂, 调用方不许当 True 用
      环境没装 javac/java → 各 result status="env_error", passed=False
        - 注意: 这是"没判成"而不是"修错了", detail 里写明了原因
    """
    clean_checks = [_strip_fence(c) for c in (checks or []) if str(c or "").strip()]
    if not clean_checks:
        return {"passed": None, "total": 0, "results": [],
                "detail": "no checks（skill 未携带 ```check 块, 不判过也不判挂）"}

    source_code = _strip_fence(source_code)
    src_name = _class_name(source_code)
    results = [_run_one_check(source_code, src_name, c, i, timeout_s)
               for i, c in enumerate(clean_checks)]
    passed_count = sum(1 for r in results if r["status"] == "pass")
    return {
        "passed": passed_count == len(results),
        "total": len(results),
        "passed_count": passed_count,
        "results": results,
    }


def verify_skill(skill_body: str, source_code: str, timeout_s: int = DEFAULT_TIMEOUT_S) -> Dict:
    """便利组合: parse_checks + run_checks（skill 正文 → 直接验候选修复）。"""
    return run_checks(source_code, parse_checks(skill_body), timeout_s=timeout_s)
