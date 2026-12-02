#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""F5 定位评测 harness —— repo 级定位（Defects4J Math）四种驱动 + 分层判分。

口径纪律（reademe/升级可行性_repo定位与自主循环.md §4.0/§4.3，冻结于
data/localization/LEAK_POLICY.md，本脚本只消费不修改）：
  * 判分 = 零 LLM 集合比对：预测相对路径 vs gold_rel_paths（题库已按每题
    buggy_sha 换算好，混合布局 src/main/java 与 src/java 都在里面，不许自己拼）。
  * bug 4 陷阱：两个真值类同名不同包 —— 只比完整相对路径，永不比 simple name。
  * 每个 agent 数字必须并列同 cell、同子集的正则基线（--regex 驱动，零 LLM），
    增量 = 差值。cell D（m2 题面）正则基线 = 0，那里才是干净定位能力。
  * 定位 accuracy@k 与修复 %resolved 是两回事：不同语料不同口径，分表报，
    永不说 "repo 级修复"。
  * cell D 报数三档：全量 n / 剔残留真值类名(38,96) / 剔 bare(m2 只剩异常类型)。

四种驱动（--mode）：
  mock          假预测函数打通全流程（零 LLM，零网络）。
  regex         零 LLM 正则基线：复用 scripts/localization/build_problem_bank.py
                的冻结实现 baseline_predict（栈帧规则 + XxxTest→Xxx 只剥一个后缀），
                FQCN 候选按每题 repo_layout.src_dir 换算成相对路径再判分。
                rank-1 出一个答案，rank-3 出前三个候选。
  deterministic Agentless 式两段 prompt，每题恰好 2 次 llm_complete（关 thinking）：
                ① repo_tree(max_depth=8) 骨架 + 题面 → top-5 可疑文件（JSON）；
                ② RepoTools.read_file 取选中文件内容（工具层 ≤2000 字符截断）
                   → 确认最终文件 + 行号范围（JSON）。
                模型给的路径做确定性解析（存在性检查/目录展开/glob 按 basename
                兜底），不额外调 LLM。
  agent         import agent/localizer.py 的 localize(repo_dir, issue_text, max_steps)
                （F6 并行施工中）。接口约定返回 {"files","lines","steps"}。
                import 失败 → 打印提示跳过，不自己造轮子。

题面（--variant / --cell）：
  --regex 默认跑四 cell 全套（A=all106×raw, C=all106×m1, D=all106×m2,
  B=clean18×raw）并对照 F2 冻结数字自检；deterministic/agent 主评测默认
  det20 子集 × m2（cell D），--variant trigger_raw 加跑泄露对照列。

网络纪律：429/超时 → 退避 30/45/60s 重试 ≤3 次，仍失败记 env_error 继续，不中止。
安全纪律：永不打印 .env 内容 / API key；LLM 走 agent/llm_client.py llm_complete。

产出：data/benchmark/localization_eval_<ts>.md + 同名 .json（每题明细：
预测、真值、命中、耗时、env_error）。

用法示例：
  python scripts/run_localization_eval.py --mode mock
  python scripts/run_localization_eval.py --mode regex
  python scripts/run_localization_eval.py --mode regex --subset downloaded
  python scripts/run_localization_eval.py --mode deterministic              # det20 × m2
  python scripts/run_localization_eval.py --mode deterministic --variant trigger_raw
  python scripts/run_localization_eval.py --mode agent --subset det20       # F6 就绪后
"""
from __future__ import annotations

import argparse
import asyncio
import inspect
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "localization"))

# Windows 控制台 GBK → 强制 utf-8 输出，防中文/树形字符打印崩
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# --------------------------------------------------------------------------- #
# 环境：.env 加载（永不打印内容）+ 评测一律关 thinking（llm_client.py:111-116）
# --------------------------------------------------------------------------- #
try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env", override=True)
except Exception:
    pass  # dotenv 缺失时用进程环境

os.environ["ANTHROPIC_DISABLE_THINKING"] = "1"  # 评测提速开关，强制

BANK_PATH = ROOT / "data" / "localization" / "math_problems.json"
MANIFEST_PATH = ROOT / "data" / "repos" / "math" / "manifest.json"
OUT_DIR = ROOT / "data" / "benchmark"

# F2 冻结的正则基线数字（LEAK_POLICY.md §3.1）—— --mode regex 全量跑必须复现
FROZEN_REGEX = {
    ("trigger_raw", "all"):        {"acc1": 0.5849, "acc3": 0.8019, "oracle": 0.8302},
    ("trigger_masked_m1", "all"):  {"acc1": 0.5377, "acc3": 0.6509, "oracle": 0.6698},
    ("trigger_masked_m2", "all"):  {"acc1": 0.0000, "acc3": 0.0000, "oracle": 0.0000},
    ("trigger_raw", "clean18"):    {"acc1": 0.0000, "acc3": 0.0000, "oracle": 0.0000},
}

# cell D 两个已知毛病（LEAK_POLICY §4.2）——报数三档用
RESIDUAL_IDS = {38, 96}          # m2 残留真值类名（异常类型/断言消息里）
# bare（m2 只剩异常类型无消息）从题库 mask_selfcheck.m2_is_bare 逐题取，不写死

# det20 固定清单（选取规则：已下载树 ∩ 非 bare ∩ 非残留；干净 10 取非 bare
# 干净题按 id 升序前 9 + 87（老布局 src/java 覆盖，验证混合布局判分链）；
# 泄露对照 10 = 已下载泄露题里全部非 bare 的 10 道，direct_stack 5 + naming 5）。
DET20_CLEAN = [10, 12, 29, 50, 64, 65, 68, 71, 76, 87]
DET20_LEAKED = [1, 2, 3, 5, 8, 9, 11, 13, 14, 66]
DET20_IDS = DET20_CLEAN + DET20_LEAKED

VARIANTS = ("trigger_raw", "trigger_masked_m1", "trigger_masked_m2")
CELL_VARIANT = {"A": "trigger_raw", "B": "trigger_raw",
                "C": "trigger_masked_m1", "D": "trigger_masked_m2"}

LLM_BACKOFFS = (30, 45, 60)      # 429/超时退避秒数，重试 ≤3 次


# --------------------------------------------------------------------------- #
# 冻结正则基线实现（单一口径来源，不重抄）
# --------------------------------------------------------------------------- #
import build_problem_bank as bpb  # noqa: E402  (scripts/localization 已入 sys.path)


# --------------------------------------------------------------------------- #
# 数据加载
# --------------------------------------------------------------------------- #
def load_bank() -> Dict:
    with open(BANK_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def load_manifest() -> Dict[str, Dict]:
    if not MANIFEST_PATH.exists():
        return {}
    with open(MANIFEST_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def tree_ok(entry: Optional[Dict]) -> bool:
    """manifest 条目存在、verified、目录非空。"""
    if not entry or not entry.get("verified"):
        return False
    d = ROOT / entry["repo_dir"]
    return d.is_dir() and any(d.iterdir())


# --------------------------------------------------------------------------- #
# 路径归一 + 判分（零 LLM 集合比对；比完整相对路径，永不比 simple name）
# --------------------------------------------------------------------------- #
def norm_rel(p: Any, repo_dir: Optional[str] = None) -> Optional[str]:
    if not isinstance(p, str):
        return None
    p = p.strip().strip("`\"'").replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    if repo_dir:
        rd = str(repo_dir).replace("\\", "/").rstrip("/")
        for pref in (rd + "/", rd.split("/")[-1] + "/"):
            if p.startswith(pref):
                p = p[len(pref):]
    m = re.match(r"^data/repos/math/\d+/(.+)$", p)
    if m:
        p = m.group(1)
    p = p.lstrip("/")
    return p or None


def score_paths(preds: List[str], golds: List[str]) -> Dict[str, Any]:
    """preds 是排序后的预测相对路径（rank1 在前）。golds = gold_rel_paths。

    多真值题两个口径都算：any=命中任一 gold；all=gold 全被命中。
    大小写不敏感命中单独标注（Windows 盘不区分大小写，但记录里要看得见）。
    """
    gset = set(golds)
    glower = {g.lower(): g for g in golds}
    notes: List[str] = []
    fixed = []
    for p in preds:
        if p in gset or p.lower() not in glower:
            fixed.append(p)
        else:
            fixed.append(glower[p.lower()])
            notes.append(f"case_insensitive_match:{p}")
    p1 = fixed[0] if fixed else None
    top3 = fixed[:3]
    return {
        "acc1_any": bool(p1 and p1 in gset),
        "acc1_all": bool(p1 and gset <= {p1}),
        "hit3_any": bool(set(top3) & gset),
        "hit3_all": bool(gset <= set(top3)),
        "notes": notes,
    }


# --------------------------------------------------------------------------- #
# 驱动 1：mock（打通全流程；零 LLM）
# --------------------------------------------------------------------------- #
def mock_predict(repo_dir: Optional[Path]) -> Tuple[List[str], Dict]:
    from agent.repo_tools import RepoTools
    if not repo_dir or not repo_dir.is_dir():
        return ["mock/no_tree.java"], {"pred_kind": "mock_no_tree"}
    rt = RepoTools(repo_dir)
    g = rt.dispatch("glob_search", {"pattern": "*.java"})
    hits = (g.get("meta") or {}).get("hits") or []
    preds = [h for h in hits if not h.endswith("/")][:3] or ["mock/empty.java"]
    return preds, {"pred_kind": "mock_glob_first"}


# --------------------------------------------------------------------------- #
# 驱动 2：regex（冻结基线；FQCN 候选 → 每题 src_dir 换算相对路径）
# --------------------------------------------------------------------------- #
def regex_predict(problem: Dict, variant: str) -> Tuple[List[str], Dict]:
    text = problem["issue_variants"].get(variant)
    if variant == "jira_text":
        text = problem.get("jira_text")
    if not text:
        return [], {"pred_kind": "regex", "rule": None, "fqcn_candidates": []}
    pred = bpb.baseline_predict(text)
    if pred is None:
        return [], {"pred_kind": "regex", "rule": None, "fqcn_candidates": []}
    src_dir = problem["repo_layout"]["src_dir"]   # 混合布局：不许写死 src/main/java
    paths = [bpb.fqcn_to_rel_path(c, src_dir) for c in pred["candidates"]]
    return paths, {"pred_kind": "regex", "rule": pred["rule"],
                   "fqcn_rank1": pred["fqcn"], "fqcn_candidates": pred["candidates"][:6]}


# --------------------------------------------------------------------------- #
# LLM 调用（llm_client.llm_complete；退避重试；错误不回显任何凭据）
# --------------------------------------------------------------------------- #
async def llm_call(messages: List[Dict[str, str]], budget: Dict,
                   tag: str = "") -> Tuple[Optional[str], Optional[str], float]:
    """返回 (text, env_error, elapsed_s)。重试 ≤3 次（退避 30/45/60s），仍败记 env_error。"""
    from agent.llm_client import llm_complete
    if budget["calls"] >= budget["max"]:
        return None, f"budget_exhausted({tag})", 0.0
    last_err, t0 = None, time.time()
    for attempt in range(len(LLM_BACKOFFS) + 1):
        budget["calls"] += 1
        budget["attempts"] += 1
        try:
            out = await llm_complete(messages, max_tokens=1500)
            return out, None, time.time() - t0
        except asyncio.CancelledError:
            raise
        except Exception as e:                       # 429/超时/解析失败统一折叠
            msg = str(e)[:200]
            last_err = f"{type(e).__name__}: {msg}"
            if attempt < len(LLM_BACKOFFS):
                await asyncio.sleep(LLM_BACKOFFS[attempt])
    return None, f"{tag}: {last_err}", time.time() - t0


def extract_json(text: str) -> Optional[Any]:
    """从模型输出里抠第一个 JSON 对象/数组（容忍 ```json 围栏和前后废话）。"""
    if not text:
        return None
    t = re.sub(r"```(?:json)?", " ", text)
    for pat in (r"\{.*\}", r"\[.*\]"):
        m = re.search(pat, t, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                continue
    return None


# --------------------------------------------------------------------------- #
# 驱动 3：deterministic（Agentless 式两段 prompt；每题恰好 2 次 llm_complete）
# --------------------------------------------------------------------------- #
STAGE1_SYSTEM = (
    "You are a fault-localization expert for Java repositories. "
    "Given a repository directory skeleton and a failing-test report, pick the TOP-5 "
    "most suspicious SOURCE files (production code, not tests) that likely contain "
    "the root cause. The tree is truncated: if the exact file is not visible, infer "
    "its path from the package structure and the fully-qualified exception types in "
    "the report (e.g. exception org.example.foo.BarError usually lives in "
    "<src_root>/org/example/foo/). Reply with ONLY a JSON object, no prose:\n"
    '{"files": ["<repo-relative path>", "<...>", "<...>", "<...>", "<...>"]}\n'
    "Most suspicious first. Paths are relative to the repo root, e.g. "
    "src/main/java/org/apache/commons/math3/fraction/Fraction.java"
)

STAGE2_SYSTEM = (
    "You are a fault-localization expert for Java repositories. "
    "Given the failing-test report and excerpts of candidate files (each truncated "
    "to its first 2000 chars), decide which ONE candidate file contains the root "
    "cause of the failure, and the line range that the fix would touch. "
    "Reply with ONLY a JSON object, no prose:\n"
    '{"file": "<one of the candidate paths>", "lines": [<start>, <end>], '
    '"reason": "<<= 20 words"}'
)


def resolve_files(rt, raw_list: List[Any], budget_n: int = 5) -> Tuple[List[str], List[str]]:
    """把模型给的路径确定性解析成树内真实存在的文件（零 LLM）。

    顺序保持；目录 → 展开其 .java 直接子文件；不存在 → glob 按 basename 找；
    还不行 → glob 按 stem 模糊找；全部失败记 note。
    """
    resolved: List[str] = []
    notes: List[str] = []

    def add(p: str, how: str) -> None:
        if p not in resolved and len(resolved) < budget_n:
            resolved.append(p)
            if how != "exact":
                notes.append(f"resolved[{how}]:{p}")

    for item in raw_list:
        if len(resolved) >= budget_n:
            break
        p = norm_rel(item)
        if not p:
            continue
        r = rt.dispatch("read_file", {"rel_path": p, "max_chars": 1})
        if r.get("ok"):
            add(p, "exact")
            continue
        d = rt.dispatch("list_dir", {"rel_path": p})
        if d.get("ok"):                       # 模型给了目录 → 展开直接子 .java
            kids = [e[:-1] if e.endswith("/") else e
                    for e in (d.get("meta") or {}).get("entries", [])]
            for k in sorted(k for k in kids if k.endswith(".java")):
                add((p.rstrip("/") + "/" + k), "dir-expand")
            continue
        base = p.rsplit("/", 1)[-1]
        if not base.endswith(".java"):
            base += ".java"
        g = rt.dispatch("glob_search", {"pattern": base})
        hits = [h for h in ((g.get("meta") or {}).get("hits") or []) if not h.endswith("/")]
        if hits:
            add(hits[0], "glob-basename")
            continue
        stem = base[: -len(".java")]
        if len(stem) >= 4:
            g2 = rt.dispatch("glob_search", {"pattern": f"*{stem}*.java"})
            hits2 = [h for h in ((g2.get("meta") or {}).get("hits") or [])
                     if not h.endswith("/")]
            if hits2:
                add(hits2[0], "glob-fuzzy")
                continue
        notes.append(f"unresolved:{p}")
    return resolved, notes


async def deterministic_predict(problem: Dict, repo_dir: Path, budget: Dict,
                                ) -> Tuple[List[str], Dict]:
    from agent.repo_tools import RepoTools
    rt = RepoTools(repo_dir)
    variant = budget["variant"]
    issue = problem["issue_variants"].get(variant, "")
    detail: Dict[str, Any] = {"pred_kind": "deterministic", "variant": variant}

    # ---- 第 1 段：目录树骨架 + 题面 → top-5 可疑文件 ----------------------- #
    tree = rt.dispatch("repo_tree", {"max_depth": 8, "only_ext": (".java",)})
    tree_content = tree.get("content", "")
    tmeta = tree.get("meta") or {}
    detail["tree_meta"] = {k: tmeta.get(k) for k in
                           ("files_matched", "files_shown", "dirs_shown",
                            "files_beyond_depth", "max_depth")}
    msgs1 = [
        {"role": "system", "content": STAGE1_SYSTEM},
        {"role": "user", "content":
            f"## Repository tree (Java files; skeleton, truncated by tool)\n"
            f"{tree_content}\n\n"
            f"## Failing-test report\n{issue}\n\n"
            f"Pick the top-5 most suspicious source files. Reply with the JSON object only."},
    ]
    out1, err1, el1 = await llm_call(msgs1, budget, tag=f"stage1(bug{problem['bug_id']})")
    detail["stage1_elapsed_s"] = round(el1, 1)
    if err1:
        return [], {**detail, "env_error": err1, "stage2": "skipped_stage1_failed"}
    detail["stage1_raw"] = (out1 or "")[:800]

    parsed = extract_json(out1 or "")
    cands: List[Any] = []
    how = "json"
    if isinstance(parsed, dict) and isinstance(parsed.get("files"), list):
        cands = parsed["files"]
    elif isinstance(parsed, list):
        cands = parsed
    else:                                       # JSON 解析失败 → 确定性抠 .java 路径
        cands = re.findall(r"[\w./$-]+\.java", out1 or "")
        how = "regex-fallback"
    detail["stage1_parse"] = how
    files, notes = resolve_files(rt, cands)
    detail["stage1_files"] = files
    detail["path_notes"] = notes
    if not files:
        return [], {**detail, "no_resolvable_files": True}

    # ---- 第 2 段：候选文件内容 → 确认最终文件 + 行号范围 ------------------- #
    excerpts = []
    for i, f in enumerate(files, 1):
        r = rt.dispatch("read_file", {"rel_path": f})   # 工具层 ≤2000 字符截断
        body = r.get("content", "") if r.get("ok") else f"[read failed: {r.get('error')}]"
        trunc = " (truncated)" if r.get("truncated") else ""
        excerpts.append(f"### candidate {i}: {f}{trunc}\n```java\n{body}\n```")
    msgs2 = [
        {"role": "system", "content": STAGE2_SYSTEM},
        {"role": "user", "content":
            f"## Failing-test report\n{issue}\n\n"
            f"## Candidate file excerpts\n" + "\n\n".join(excerpts) +
            "\n\nWhich ONE candidate file contains the root cause? Reply with the JSON object only."},
    ]
    out2, err2, el2 = await llm_call(msgs2, budget, tag=f"stage2(bug{problem['bug_id']})")
    detail["stage2_elapsed_s"] = round(el2, 1)
    if err2:
        # 第 2 段失败 → 确定性回退：第 1 段 top-1 当 rank-1（记 env_error，继续）
        return files, {**detail, "env_error": err2,
                       "stage2": "failed_fallback_to_stage1_rank"}

    detail["stage2_raw"] = (out2 or "")[:800]
    p2 = extract_json(out2 or "")
    final, lines = None, None
    if isinstance(p2, dict):
        lines = p2.get("lines")
        f = norm_rel(p2.get("file"), str(repo_dir))
        if f:
            if f in files:
                final = f
            else:
                more, n2 = resolve_files(rt, [f], budget_n=1)
                detail.setdefault("path_notes", []).extend(n2)
                if more:
                    final = more[0]
                else:
                    detail["stage2_file_not_resolved"] = f
    if final is None:
        final = files[0]
        detail["stage2_parse"] = "fallback_stage1_top1"
    else:
        detail["stage2_parse"] = "json"
    detail["lines"] = lines
    ranked = [final] + [f for f in files if f != final]
    return ranked, detail


# --------------------------------------------------------------------------- #
# 驱动 4：agent（F6 localizer；import 失败 → 打印提示跳过）
# --------------------------------------------------------------------------- #
def load_localizer():
    try:
        from agent.localizer import localize          # noqa: F401
        return localize, None
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


async def agent_predict(localize, problem: Dict, repo_dir: Path,
                        max_steps: int) -> Tuple[List[str], Dict]:
    issue = problem["issue_variants"].get(_RUN_VARIANT, "")
    t0 = time.time()
    res = localize(str(repo_dir), issue, max_steps)
    if inspect.isawaitable(res):
        res = await res
    el = time.time() - t0
    detail = {"pred_kind": "agent", "elapsed_s": round(el, 1)}
    if not isinstance(res, dict):
        return [], {**detail, "env_error": f"localize returned {type(res).__name__}, expected dict"}
    # F6 叮嘱②：判停三态（submitted/budget_exhausted/error）进报告，两态占比要分开算
    detail["status"] = res.get("status")
    detail["steps"] = res.get("steps")
    detail["lines"] = res.get("lines")
    detail["evidence"] = res.get("evidence")
    detail["trajectory"] = res.get("trajectory")
    if res.get("error"):
        detail["agent_error"] = str(res["error"])[:300]   # 畸形 JSON 三连等协议级失败原因
    if res.get("env_error"):
        detail["env_error"] = f"localizer: {res['env_error']}"[:300]
    files = res.get("files") or []
    if isinstance(files, str):
        files = [files]
    raw_preds = [p for p in (norm_rel(f, str(repo_dir)) for f in files) if p]
    detail["agent_files_raw"] = raw_preds
    # F6 叮嘱①：budget_exhausted 兜底可能是裸文件名/缺前缀路径——与 deterministic
    # 侧同一套确定性解析（存在性检查 → glob basename/fuzzy 兜底，零 LLM），
    # 两驱动判分口径才公平。解析动作记入 path_notes。
    if raw_preds and repo_dir and repo_dir.is_dir():
        from agent.repo_tools import RepoTools
        rt = RepoTools(repo_dir)
        preds, notes = resolve_files(rt, raw_preds, budget_n=max(len(raw_preds), 3))
        if notes:
            detail["path_notes"] = notes
    else:
        preds = raw_preds
    return preds, detail


# --------------------------------------------------------------------------- #
# 评测循环
# --------------------------------------------------------------------------- #
def build_records(mode: str, section: str, cell: str, ids: List[int], variant: str,
                  bank: Dict, manifest: Dict, budget: Dict, args) -> List[Dict]:
    problems = {pr["bug_id"]: pr for pr in bank["problems"]}
    clean_ids = set(bank["meta"]["leak_accounting"]["actual"]["clean_ids"])
    records: List[Dict] = []
    localize = None
    if mode == "agent":
        localize, lerr = load_localizer()
        if localize is None:
            print(f"[agent] agent/localizer.py 未就绪或 import 失败：{lerr}")
            print("[agent] F6 并行施工中 —— 按任务约定跳过，不自己造轮子。")
            print("[agent] 就绪后复跑：python scripts/run_localization_eval.py "
                  "--mode agent --subset det20")
            return records

    for i, bid in enumerate(ids, 1):
        pr = problems[bid]
        entry = manifest.get(str(bid))
        repo_dir = (ROOT / entry["repo_dir"]) if entry else None
        needs_tree = mode in ("deterministic", "agent", "mock")
        rec: Dict[str, Any] = {
            "bug_id": bid, "section": section, "cell": cell, "variant": variant,
            "leak_class": pr["leak_class"],
            "group": "clean" if bid in clean_ids else "leaked",
            "multi_gold": len(pr["gold_rel_paths"]) > 1,
            "is_bare": bool(pr["mask_selfcheck"].get("m2_is_bare")),
            "is_residual": bid in RESIDUAL_IDS,
            "gold_rel_paths": pr["gold_rel_paths"],
        }
        t0 = time.time()
        preds, detail, env_error = [], {}, None
        if needs_tree and not tree_ok(entry):
            env_error = f"no_tree(data/repos/math/{bid} 缺失或未 verified)"
        elif mode == "mock":
            preds, detail = mock_predict(repo_dir)
        elif mode == "regex":
            preds, detail = regex_predict(pr, variant)
        elif mode == "deterministic":
            budget["variant"] = variant
            preds, detail = asyncio.run(deterministic_predict(pr, repo_dir, budget))
            env_error = detail.pop("env_error", None)
        elif mode == "agent":
            preds, detail = asyncio.run(agent_predict(localize, pr, repo_dir,
                                                      args.max_steps))
            env_error = detail.pop("env_error", None)
        rec["pred_ranked"] = preds
        rec["pred_rank1"] = preds[0] if preds else None
        rec.update({k: v for k, v in detail.items() if k != "pred_kind"})
        rec["pred_kind"] = detail.get("pred_kind", mode)
        sc = score_paths(preds, pr["gold_rel_paths"])
        rec["hit"] = {k: sc[k] for k in ("acc1_any", "acc1_all", "hit3_any", "hit3_all")}
        rec.setdefault("path_notes", [])
        rec["path_notes"] += sc["notes"]
        rec["env_error"] = env_error
        rec["wall_s"] = round(time.time() - t0, 1)
        records.append(rec)
        mark = "HIT1" if rec["hit"]["acc1_any"] else ("hit3" if rec["hit"]["hit3_any"] else "miss")
        flag = f" ENV_ERROR({env_error[:60]})" if env_error else ""
        print(f"  [{i:>3}/{len(ids)}] bug {bid:>3} ({pr['leak_class']:<17}) "
              f"{mark:<4} {rec['wall_s']:>6.1f}s{flag}", flush=True)
        if args.limit and i >= args.limit:
            break
    return records


def summarize(records: List[Dict]) -> Dict[str, Any]:
    n = len(records)
    if not n:
        return {"n": 0}
    env_errs = [r["bug_id"] for r in records if r.get("env_error")]
    walls = [r.get("wall_s", 0.0) for r in records]
    steps = [r.get("steps") for r in records if isinstance(r.get("steps"), int)]
    return {
        "n": n,
        "acc1_any": round(sum(r["hit"]["acc1_any"] for r in records) / n, 4),
        "acc1_all": round(sum(r["hit"]["acc1_all"] for r in records) / n, 4),
        "hit3_any": round(sum(r["hit"]["hit3_any"] for r in records) / n, 4),
        "hit3_all": round(sum(r["hit"]["hit3_all"] for r in records) / n, 4),
        "env_errors": env_errs,
        "n_env_errors": len(env_errs),
        "mean_wall_s": round(sum(walls) / n, 1),
        "total_wall_s": round(sum(walls), 1),
        "mean_steps": round(sum(steps) / len(steps), 2) if steps else None,
    }


def tier_ids(records: List[Dict]) -> Dict[str, List[int]]:
    """cell D 三档（+一档补充）：全量 / 剔残留 / 剔 bare / 两者都剔。"""
    all_ids = [r["bug_id"] for r in records]
    return {
        "all": all_ids,
        "minus_residual": [r["bug_id"] for r in records if not r["is_residual"]],
        "minus_bare": [r["bug_id"] for r in records if not r["is_bare"]],
        "minus_both": [r["bug_id"] for r in records
                       if not r["is_bare"] and not r["is_residual"]],
    }


# --------------------------------------------------------------------------- #
# section 编排
# --------------------------------------------------------------------------- #
def resolve_sections(args, bank: Dict, manifest: Dict) -> List[Tuple[str, str, List[int], str]]:
    """返回 [(section_name, cell, ids, variant)]。"""
    problems = {pr["bug_id"]: pr for pr in bank["problems"]}
    all_ids = sorted(problems)
    clean_ids = sorted(bank["meta"]["leak_accounting"]["actual"]["clean_ids"])
    downloaded = sorted(int(k) for k, v in manifest.items() if tree_ok(v))
    clean_avail = sorted(i for i in downloaded if i in set(clean_ids))

    if args.bug_ids:
        ids = [int(x) for x in args.bug_ids.split(",") if x.strip()]
        variant = args.variant or "trigger_masked_m2"
        cell = next((c for c, v in CELL_VARIANT.items() if v == variant and c != "B"), "D")
        return [("custom", cell, ids, variant)]

    if args.mode == "regex":
        if args.subset == "downloaded":
            return [("A_downloaded", "A", downloaded, "trigger_raw"),
                    ("B_clean_avail", "B", clean_avail, "trigger_raw")]
        if args.cell:
            if args.cell == "B":
                return [("B_clean18", "B", clean_ids, "trigger_raw")]
            return [(f"{args.cell}_all106", args.cell, all_ids, CELL_VARIANT[args.cell])]
        # 默认四 cell 全套 + 冻结数字自检
        return [("A_all106", "A", all_ids, "trigger_raw"),
                ("C_all106", "C", all_ids, "trigger_masked_m1"),
                ("D_all106", "D", all_ids, "trigger_masked_m2"),
                ("B_clean18", "B", clean_ids, "trigger_raw")]

    # deterministic / agent / mock：主评测 = det20 × m2（cell D）
    variant = args.variant or "trigger_masked_m2"
    cell = args.cell or ("D" if variant == "trigger_masked_m2" else
                         "A" if variant == "trigger_raw" else "C")
    if cell == "B":
        variant = "trigger_raw"
    subset = args.subset or "det20"
    if subset == "det20":
        ids = [i for i in DET20_IDS if i in set(downloaded)]
        missing = sorted(set(DET20_IDS) - set(ids))
        if missing:
            print(f"[warn] det20 清单里缺树：{missing}（按实际可用跑）")
        return [(f"{'D' if variant == 'trigger_masked_m2' else cell}_det20",
                 cell, ids, variant)]
    if subset == "downloaded":
        ids = downloaded if cell != "B" else clean_avail
        return [(f"{cell}_downloaded", cell, ids, variant)]
    if subset == "clean_avail":
        return [(f"{cell}_clean_avail", cell, clean_avail, variant)]
    ids = all_ids if cell != "B" else clean_ids
    if cell in ("A", "C", "D") and args.mode != "regex":
        ids = [i for i in ids if i in set(downloaded)]  # 树模式必须有树
    return [(f"{cell}_all", cell, ids, variant)]


# --------------------------------------------------------------------------- #
# 报告
# --------------------------------------------------------------------------- #
def fmt_pct(x: Optional[float]) -> str:
    return "  -  " if x is None else f"{x * 100:5.1f}%"


def check_frozen(mode: str, sections_out: List[Dict], bank: Dict) -> List[Dict]:
    """regex 全量跑 → 对照 F2 冻结数字（LEAK_POLICY §3.1）逐 cell 自检。"""
    rows = []
    problems = bank["problems"]
    clean_ids = set(bank["meta"]["leak_accounting"]["actual"]["clean_ids"])
    for so in sections_out:
        if not so["section"].endswith("all106") and not so["section"].endswith("clean18"):
            continue
        variant = so["variant"]
        scope = "clean18" if so["section"].endswith("clean18") else "all"
        key = (variant, scope)
        sub = sorted(clean_ids) if scope == "clean18" else None
        mine = so["summary"]
        frozen_impl = bpb.score_baseline(problems, variant, sub)
        exp = FROZEN_REGEX.get(key)
        row = {
            "cell": so["cell"], "variant": variant, "scope": scope, "n": mine["n"],
            "harness_acc1": mine["acc1_any"], "harness_acc3": mine["hit3_any"],
            "frozen_impl_acc1": frozen_impl.get("accuracy_at_1"),
            "frozen_impl_acc3": frozen_impl.get("accuracy_at_3"),
            "frozen_impl_oracle": frozen_impl.get("oracle_ceiling"),
            "expected_acc1": exp["acc1"] if exp else None,
            "expected_acc3": exp["acc3"] if exp else None,
            "expected_oracle": exp["oracle"] if exp else None,
        }
        ok = True
        if exp:
            ok = (abs(row["harness_acc1"] - exp["acc1"]) < 5e-5
                  and abs(row["harness_acc3"] - exp["acc3"]) < 5e-5)
        # 本 harness 路径判分 vs 冻结 FQCN 判分必须一致
        ok = ok and (abs((row["frozen_impl_acc1"] or 0) - row["harness_acc1"]) < 5e-5
                     and abs((row["frozen_impl_acc3"] or 0) - row["harness_acc3"]) < 5e-5)
        row["PASS"] = bool(ok)
        rows.append(row)
    return rows


def write_reports(ts: str, args, sections_out: List[Dict], frozen_rows: List[Dict],
                  budget: Dict, bank: Dict, manifest: Dict) -> Tuple[Path, Path]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    json_path = OUT_DIR / f"localization_eval_{ts}.json"
    md_path = OUT_DIR / f"localization_eval_{ts}.md"
    clean_ids = set(bank["meta"]["leak_accounting"]["actual"]["clean_ids"])
    downloaded = sorted(int(k) for k, v in manifest.items() if tree_ok(v))
    clean_avail = sorted(i for i in downloaded if i in clean_ids)

    doc = {
        "generated_at": ts,
        "task": "F5 localization eval",
        "config": {
            "mode": args.mode, "cell": args.cell, "subset": args.subset,
            "variant": args.variant, "bug_ids": args.bug_ids,
            "model": os.environ.get("ANTHROPIC_MODEL", "(env default)"),
            "thinking_disabled": True,
            "max_steps_agent": args.max_steps,
            "llm_budget_max": budget["max"],
            "llm_calls_logical": budget["calls"],
            "llm_attempts_total": budget["attempts"],
            "det20_clean": DET20_CLEAN, "det20_leaked": DET20_LEAKED,
        },
        "data": {
            "bank": str(BANK_PATH.relative_to(ROOT)),
            "n_problems": len(bank["problems"]),
            "n_trees_available": len(downloaded),
            "clean_layer_n": len(clean_avail),
            "clean_layer_ids": clean_avail,
            "note_79": ("bug 79 树已就位（manifest verified），干净层按 18 算"
                        if 79 in clean_avail else
                        "bug 79 树未就位，干净层按 17 算"),
        },
        "sections": sections_out,
        "frozen_check": frozen_rows,
        "discipline": ("定位 accuracy@k（真 Math 语料，零构建集合比对）与修复 %resolved"
                       "（合成单文件语料，真 javac）不同语料不同口径，分表报，不许混排；"
                       "永不说 repo 级修复。"),
    }
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1, sort_keys=False)

    L: List[str] = []
    L.append(f"# 定位评测报告 localization_eval_{ts}")
    L.append("")
    L.append(f"- mode=`{args.mode}`  model=`{doc['config']['model']}`  thinking=disabled")
    L.append(f"- LLM 调用：逻辑 {budget['calls']} 次 / 含重试 {budget['attempts']} 次"
             f"（预算上限 {budget['max']}）")
    L.append(f"- 题库：{doc['data']['n_problems']} 题；可用树：{doc['data']['n_trees_available']}"
             f"；干净层 n={doc['data']['clean_layer_n']}（{doc['data']['note_79']}）")
    L.append("- 判分：预测相对路径 vs gold_rel_paths 完整路径集合比对（零 LLM）。"
             "多真值题 any/all 双口径。定位 accuracy ≠ 修复 %resolved，分表报。")
    L.append("")
    L.append("## 主表（每行并列同 cell 同子集正则基线）")
    L.append("")
    L.append("| section | cell | 题面 | n | acc@1(any) | acc@1(all) | hit@3(any) | hit@3(all) | 正则基线acc@1 | 正则hit@3 | Δacc@1 | env_err | 均耗时s |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for so in sections_out:
        s, b = so["summary"], so["baseline_summary"]
        d = (round(s["acc1_any"] - b["acc1_any"], 4)
             if s.get("n") and b.get("n") and args.mode != "regex" else None)
        L.append(
            f"| {so['section']} | {so['cell']} | `{so['variant'].replace('trigger_','')}` "
            f"| {s.get('n',0)} | {fmt_pct(s.get('acc1_any'))} | {fmt_pct(s.get('acc1_all'))} "
            f"| {fmt_pct(s.get('hit3_any'))} | {fmt_pct(s.get('hit3_all'))} "
            f"| {fmt_pct(b.get('acc1_any'))} | {fmt_pct(b.get('hit3_any'))} "
            f"| {'  -  ' if d is None else f'{d*100:+5.1f}pp'} "
            f"| {s.get('n_env_errors',0)} | {s.get('mean_wall_s','-')} |")
    L.append("")

    for so in sections_out:
        if so["variant"] != "trigger_masked_m2":
            continue
        L.append(f"## cell D 三档（{so['section']}；剔残留=bug 38/96，剔 bare=m2 无消息）")
        L.append("")
        L.append("| 档 | n | acc@1(any) | hit@3(any) | 正则基线acc@1 | 正则hit@3 |")
        L.append("|---|---|---|---|---|---|")
        recs = so["records"]
        tiers = tier_ids(recs)
        for tname, label in (("all", "全量"), ("minus_residual", "剔残留(38,96)"),
                             ("minus_bare", "剔bare"), ("minus_both", "剔两者(补充)")):
            ids = set(tiers[tname])
            sub = [r for r in recs if r["bug_id"] in ids]
            bsub = [r for r in so["baseline_records"] if r["bug_id"] in ids]
            sm, bm = summarize(sub), summarize(bsub)
            L.append(f"| {label} | {sm.get('n',0)} | {fmt_pct(sm.get('acc1_any'))} "
                     f"| {fmt_pct(sm.get('hit3_any'))} | {fmt_pct(bm.get('acc1_any'))} "
                     f"| {fmt_pct(bm.get('hit3_any'))} |")
        L.append("")

    mg = [r for so in sections_out for r in so["records"] if r["multi_gold"]]
    if mg:
        L.append("## 多真值题明细（any=命中任一 / all=全命中）")
        L.append("")
        L.append("| bug | gold数 | pred_rank1 | acc1_any | acc1_all | hit3_any | hit3_all |")
        L.append("|---|---|---|---|---|---|---|")
        for r in mg:
            h = r["hit"]
            L.append(f"| {r['bug_id']} | {len(r['gold_rel_paths'])} | `{r['pred_rank1']}` "
                     f"| {'Y' if h['acc1_any'] else 'n'} | {'Y' if h['acc1_all'] else 'n'} "
                     f"| {'Y' if h['hit3_any'] else 'n'} | {'Y' if h['hit3_all'] else 'n'} |")
        L.append("")

    if frozen_rows:
        L.append("## 冻结数字自检（F2/LEAK_POLICY §3.1）")
        L.append("")
        L.append("| cell | 题面 | scope | n | harness acc@1 | 期望 | 冻结实现 acc@1 | acc@3 | 期望 | oracle | 期望 | PASS |")
        L.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
        for r in frozen_rows:
            L.append(
                f"| {r['cell']} | `{r['variant'].replace('trigger_','')}` | {r['scope']} "
                f"| {r['n']} | {fmt_pct(r['harness_acc1'])} | {fmt_pct(r['expected_acc1'])} "
                f"| {fmt_pct(r['frozen_impl_acc1'])} | {fmt_pct(r['harness_acc3'])} "
                f"| {fmt_pct(r['expected_acc3'])} | {fmt_pct(r['frozen_impl_oracle'])} "
                f"| {fmt_pct(r['expected_oracle'])} | {'PASS' if r['PASS'] else '**FAIL**'} |")
        L.append("")

    if args.mode == "deterministic" and any(so["section"].endswith("det20") for so in sections_out):
        L.append("## det20 固定清单")
        L.append("")
        probs = {pr["bug_id"]: pr for pr in bank["problems"]}
        L.append(f"- 干净 10：`{DET20_CLEAN}`")
        L.append(f"- 泄露对照 10：`{DET20_LEAKED}`"
                 f"（direct_stack {sorted(i for i in DET20_LEAKED if probs[i]['leak_class']=='direct_stack')} / "
                 f"naming {sorted(i for i in DET20_LEAKED if probs[i]['leak_class']=='naming_convention')}）")
        L.append("- 选取规则：已下载树 ∩ 非 bare ∩ 非残留；干净组含 87（老布局 src/java，"
                 "验证混合布局判分链）；多真值题含 1、14、71。")
        L.append("")

    L.append("## 每题明细（完整版在同名 .json）")
    L.append("")
    L.append("| bug | section | leak | pred_rank1 | acc1 | hit3 | gold_rel_paths | wall_s | env_error |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for so in sections_out:
        for r in so["records"]:
            h = r["hit"]
            L.append(
                f"| {r['bug_id']} | {so['section']} | {r['leak_class'][:9]} "
                f"| `{r['pred_rank1'] or '-'}` | {'Y' if h['acc1_any'] else 'n'} "
                f"| {'Y' if h['hit3_any'] else 'n'} | {'; '.join(r['gold_rel_paths'])[:80]} "
                f"| {r['wall_s']} | {r['env_error'] or ''} |")
    L.append("")
    L.append("## --agent 模式就绪后的复跑命令（F7）")
    L.append("")
    L.append("```bash")
    L.append("# F6 的 agent/localizer.py 就绪后（接口：localize(repo_dir, issue_text, max_steps)")
    L.append("#  返回 {\"files\",\"lines\",\"steps\"}）：")
    L.append("python scripts/run_localization_eval.py --mode agent --subset det20            # cell D 主评测")
    L.append("python scripts/run_localization_eval.py --mode agent --subset det20 --variant trigger_raw  # 泄露对照")
    L.append("python scripts/run_localization_eval.py --mode agent --subset downloaded --cell B          # 干净层")
    L.append("```")
    L.append("")
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L))
    return md_path, json_path


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
_RUN_VARIANT = "trigger_masked_m2"   # agent_predict 读取（run() 里同步更新）


def run(args) -> int:
    global _RUN_VARIANT
    bank = load_bank()
    manifest = load_manifest()
    print(f"[cfg] mode={args.mode} bank={len(bank['problems'])}题 "
          f"trees={sum(1 for v in manifest.values() if tree_ok(v))}")
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    print(f"[cfg] ANTHROPIC_API_KEY 已配置: {has_key}（内容不回显） "
          f"thinking_disabled=True model={os.environ.get('ANTHROPIC_MODEL', '(env default)')}")
    if args.mode in ("deterministic", "agent") and not has_key:
        print("[err] 无 ANTHROPIC_API_KEY，deterministic/agent 模式无法调用 LLM")
        return 2
    if args.mode == "agent":
        _, lerr = load_localizer()
        if lerr:
            print(f"[agent] agent/localizer.py 未就绪（F6 并行施工中）：{lerr}")
            print("[agent] 按任务约定跳过。就绪后复跑：python scripts/run_localization_eval.py --mode agent --subset det20")
            return 0

    sections = resolve_sections(args, bank, manifest)
    budget = {"calls": 0, "attempts": 0, "max": args.max_llm_calls, "variant": ""}
    ts = datetime.now(timezone.utc).astimezone().strftime("%Y%m%d_%H%M%S")
    if args.tag:
        ts += "_" + re.sub(r"[^\w.-]", "", args.tag)

    problems = {pr["bug_id"]: pr for pr in bank["problems"]}
    sections_out: List[Dict] = []
    for name, cell, ids, variant in sections:
        _RUN_VARIANT = variant
        print(f"\n=== section {name} (cell {cell}, variant {variant}, n={len(ids)}) ===")
        t0 = time.time()
        recs = build_records(args.mode, name, cell, ids, variant, bank, manifest,
                             budget, args)
        # 同 cell 同子集正则基线列（零成本，每次跑都并列重算）
        if args.mode == "regex":
            base_recs = recs
        else:
            base_recs = build_records("regex", name, cell, ids, variant, bank,
                                      manifest, {"calls": 0, "attempts": 0,
                                                 "max": 0, "variant": variant}, args)
        so = {
            "section": name, "cell": cell, "variant": variant, "ids": ids,
            "records": recs, "summary": summarize(recs),
            "baseline_records": base_recs, "baseline_summary": summarize(base_recs),
            "section_wall_s": round(time.time() - t0, 1),
        }
        sections_out.append(so)
        s, b = so["summary"], so["baseline_summary"]
        print(f"--- {name}: n={s.get('n',0)} acc@1(any)={fmt_pct(s.get('acc1_any'))} "
              f"hit@3(any)={fmt_pct(s.get('hit3_any'))} | 正则基线 acc@1={fmt_pct(b.get('acc1_any'))} "
              f"hit@3={fmt_pct(b.get('hit3_any'))} | env_err={s.get('n_env_errors',0)}")
        if budget["calls"] >= budget["max"]:
            print(f"[warn] LLM 预算 {budget['max']} 用尽，后续 section 跳过 LLM 调用")

    frozen_rows = check_frozen(args.mode, sections_out, bank) if args.mode == "regex" else []
    for r in frozen_rows:
        print(f"[frozen-check] {r['cell']}/{r['scope']}: harness acc@1={r['harness_acc1']} "
              f"expected={r['expected_acc1']} -> {'PASS' if r['PASS'] else 'FAIL'}")

    md_path, json_path = write_reports(ts, args, sections_out, frozen_rows, budget,
                                       bank, manifest)
    print(f"\n[out] {md_path}")
    print(f"[out] {json_path}")
    if args.mode == "regex" and any(not r["PASS"] for r in frozen_rows):
        print("[FAIL] 冻结数字未复现 —— 详见报告 frozen_check，需查原因如实报")
        return 1
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="F5 定位评测 harness（口径见 LEAK_POLICY.md）")
    ap.add_argument("--mode", required=True,
                    choices=("mock", "regex", "deterministic", "agent"))
    ap.add_argument("--cell", choices=("A", "B", "C", "D"), default=None)
    ap.add_argument("--subset", choices=("all", "downloaded", "det20", "clean_avail"),
                    default=None)
    ap.add_argument("--variant", choices=VARIANTS, default=None)
    ap.add_argument("--bug-ids", default=None, help="逗号分隔 bug_id，显式子集")
    ap.add_argument("--max-steps", type=int, default=12, help="agent 模式 max_steps")
    ap.add_argument("--max-llm-calls", type=int, default=120, help="LLM 逻辑调用预算闸门")
    ap.add_argument("--limit", type=int, default=None, help="每 section 只跑前 N 题（调试）")
    ap.add_argument("--tag", default=None, help="输出文件名后缀标记")
    args = ap.parse_args(argv)
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
