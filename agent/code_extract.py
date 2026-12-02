"""代码抽取工具：unified diff 重放 / 围栏剥离 / 方法嫁接（零重依赖，可被 server 与 MCP 共用）。

背景：真实 LLM（qwen3.8-max 实测）修 Java bug 时输出形状不稳定——
  ① 只回 unified diff 不回完整类（diff 直接写盘必 compile_error，需拿原始代码重放）；
  ② 只回修好的**方法**不回完整类（2026-11-07 live 实测又踩到：144 字符的
     div() 方法体，裁判找不到 class 声明只能 extract_error）。
形状②用「方法嫁接」兜底：按方法名在原始类里定位同签名方法，花括号配平替换。
本模块的逻辑与 scripts/run_defects4j_eval.py 里经过 9 个离线单测的版本一致
（评测脚本保留自己的副本不动，避免重构碰坏已验证路径）。
"""
import re

__all__ = ["looks_like_diff", "apply_unified_diff", "strip_code_fence",
           "has_class_decl", "graft_method"]

_CLASS_RE = r"\b(?:public\s+)?(?:abstract\s+)?(?:final\s+)?class\s+\w+"


def has_class_decl(text: str) -> bool:
    """文本里是否有 Java class 声明（裁判落盘文件名依赖它）。"""
    return bool(text and re.search(_CLASS_RE, text))


def looks_like_diff(text: str) -> bool:
    """是否为 unified diff（有 @@ hunk 头，或成对的 +/- 行）。"""
    if not text:
        return False
    if re.search(r"^@@ -\d+", text, re.M):
        return True
    plus = re.search(r"^\+(?!\+)", text, re.M)
    minus = re.search(r"^-(?!-)", text, re.M)
    return bool(plus and minus)


def apply_unified_diff(base: str, diff: str) -> str:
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


def strip_code_fence(text: str, lang: str = "") -> str:
    """剥掉 ```lang ... ``` 围栏，返回围栏内文本；没有围栏就原样 strip 返回。

    有多个围栏时取第一个含 class/def 的（模型爱把解释和代码分块输出）。
    """
    if not text:
        return ""
    if "```" not in text:
        return text.strip()
    blocks = re.findall(r"```(?:\w+)?\s*([\s\S]*?)```", text)
    if not blocks:
        return text.strip()
    for b in blocks:
        if re.search(r"\b(?:class|def|public|void)\b", b):
            return b.strip()
    return blocks[0].strip()


# ── 方法嫁接（模型只回方法不回类时的兜底）──────────────────────

def _match_brace(text: str, i: int) -> int:
    """从 text[i]=='{' 起做花括号配平（跳过字符串/字符字面量与注释）。

    返回匹配 '}' 的下标；配不平返回 -1。
    """
    depth = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c == '"' or c == "'":
            quote = c
            i += 1
            while i < n and text[i] != quote:
                if text[i] == "\\":
                    i += 1
                i += 1
        elif c == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif c == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 1
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


# 方法签名：修饰符* 返回类型 名字(参数) {   ——  够用即可，只处理常规 Java 方法
_SIG_RE = re.compile(
    r"((?:(?:public|protected|private|static|final|synchronized)\s+)*"
    r"[\w<>\[\],.]+\s+(\w+)\s*\([^)]*\))\s*\{"
)


def graft_method(base: str, fragment: str) -> str:
    """把方法级修复片段嫁接回完整类（按方法名匹配 + 花括号配平替换）。

    适用：模型只回了修好的方法（无 class 声明），base 是原始完整类。
    保守原则：片段里解析不出完整方法、或在 base 里找不到同名方法、
    或花括号配不平 → 返回空串（宁可不接也不嫁接出半截文件）。
    """
    if not base or not fragment:
        return ""
    # 1. 从片段里解析出所有完整方法
    methods = []
    for m in _SIG_RE.finditer(fragment):
        end = _match_brace(fragment, m.end() - 1)
        if end == -1:
            return ""  # 片段自身残缺，不接
        methods.append((m.group(2), fragment[m.start():end + 1].strip()))
    if not methods:
        return ""
    # 2. 逐个替换 base 里的同名方法
    out = base
    grafted = False
    for name, frag_text in methods:
        pat = re.compile(
            r"(?:(?:public|protected|private|static|final|synchronized)\s+)*"
            r"[\w<>\[\],.]+\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{"
        )
        bm = pat.search(out)
        if not bm:
            continue
        bend = _match_brace(out, bm.end() - 1)
        if bend == -1:
            return ""  # base 配不平说明输入不是合法类，不接
        out = out[:bm.start()] + frag_text + out[bend + 1:]
        grafted = True
    return out if grafted else ""
