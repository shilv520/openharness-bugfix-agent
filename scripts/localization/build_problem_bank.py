#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Build the repo-level *localization* problem bank from local Defects4J Math metadata.

Task F2 / gate (2): freeze the leak accounting, build the 106-item problem bank,
and probe JIRA for real-report text.

WHY THIS FILE EXISTS
--------------------
The problem statement for a localization task is the failing-test output
(``trigger_tests/<id>``).  Those outputs are Java stack traces, and Java stack
traces *name the buggy class and line*.  A previous audit found that a zero-LLM
regex baseline (parse stack frames + strip the ``Test`` suffix off the failing
test class name) already scores ~82% accuracy@1 on Math-106.  So any headline
localization number is meaningless unless it is reported next to that baseline
and split into leak-stratified cells.

This script is the single source of truth for that accounting.  It:
  1. parses all 106 bugs (gold FQCNs, buggy/fixed sha, repo layout, report url),
  2. classifies each problem statement's leak channel
     (``direct_stack`` | ``naming_convention`` | ``clean``),
  3. emits three masked variants of the problem statement (raw / m1 / m2),
  4. runs the *same* leak detector over fetched JIRA text,
  5. implements the zero-LLM regex baseline and scores it on every variant,
  6. reconciles its own counts against the frozen numbers from the audit and
     prints any disagreement loudly instead of hiding it.

OUTPUT
------
``data/localization/math_problems.json`` - 106 items + a self-describing ``meta``
block so downstream consumers (harness F5, A/B smoke F7) do not have to read
this file to know what the fields mean or which variant to feed the model.

IDEMPOTENCY
-----------
Byte-identical on re-run: no timestamps, no dict-iteration-order dependence,
items sorted by ``bug_id``, JSON written with ``sort_keys=True`` and a fixed
indent.  Network is OFF by default; JIRA text already present in the output file
is carried over verbatim unless ``--fetch-jira`` is given.

USAGE
-----
    python scripts/localization/build_problem_bank.py            # offline, deterministic
    python scripts/localization/build_problem_bank.py --fetch-jira --jira-ids 1,66,79
    python scripts/localization/build_problem_bank.py --check    # verify, do not write

Stdlib only.  Network goes through ``curl -L --retry 3`` with a 30s backoff
retry, per project policy; failures are recorded, never swallowed.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Dict, List, Optional, Tuple

# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(SCRIPT_DIR, os.pardir, os.pardir))
MATH_DIR = os.path.join(
    REPO_ROOT, "data", "defects4j", "framework", "projects", "Math"
)
OUT_DIR = os.path.join(REPO_ROOT, "data", "localization")
OUT_PATH = os.path.join(OUT_DIR, "math_problems.json")

PROJECT = "Math"
SCHEMA_VERSION = "1.0"
BUG_IDS = list(range(1, 107))  # Math has exactly 106 active bugs, ids 1..106

# --------------------------------------------------------------------------- #
# The frozen numbers this script must reconcile against (reademe/升级可行性 §4.0)
# --------------------------------------------------------------------------- #

EXPECTED = {
    "total": 106,
    "leak_total": 87,
    "direct_stack": 34,
    "naming_convention": 53,
    "clean": 18,
    "clean_ids": [10, 12, 29, 33, 42, 50, 64, 65, 66, 68, 71, 74, 76, 83, 87, 88, 102, 106],
}

# --------------------------------------------------------------------------- #
# Parsing primitives
# --------------------------------------------------------------------------- #

# `--- org.apache.commons.math3.fraction.BigFractionTest::testDigitLimitConstructor`
HDR_RE = re.compile(r"^---\s+([A-Za-z0-9_$.]+)::([A-Za-z0-9_$]+)\s*$", re.M)

# `	at org.apache.commons.math3.fraction.BigFraction.<init>(BigFraction.java:306)`
# group(1)=declaring class, group(2)=method, group(3)=file:line or "Native Method"
FRAME_RE = re.compile(
    r"^[ \t]*at[ \t]+([A-Za-z0-9_$.]+)\.([A-Za-z0-9_$<>]+)\(([^)]*)\)[ \t]*$", re.M
)

# `Caused by: org.apache...Exception: message`
CAUSED_RE = re.compile(r"^[ \t]*Caused by:[ \t]*(.*)$", re.M)

# `... 32 more`
ELIDED_RE = re.compile(r"^[ \t]*\.\.\.[ \t]*\d+[ \t]*more[ \t]*$", re.M)

# Frames produced by the harness/runtime rather than by the project under test.
NOISE_PREFIXES = (
    "org.junit.",
    "junit.",
    "sun.reflect.",
    "jdk.internal.",
    "java.",
    "javax.",
    "org.apache.tools.ant.",
    "org.hamcrest.",
)

# Everything in commons-math lives under one of these roots.
APP_PREFIXES = ("org.apache.commons.math",)


def read_text(path: str) -> Tuple[str, str]:
    """Read a metadata file, preferring strict UTF-8. Returns (text, encoding)."""
    with open(path, "rb") as fh:
        raw = fh.read()
    for enc in ("utf-8", "cp1252"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8+replace"


def is_app_class(fqcn: str) -> bool:
    return fqcn.startswith(APP_PREFIXES)


def is_noise_frame(fqcn: str) -> bool:
    return fqcn.startswith(NOISE_PREFIXES)


def is_test_class(fqcn: str) -> bool:
    """A class whose *simple* name ends in Test (inner classes collapsed)."""
    simple = fqcn.rsplit(".", 1)[-1]
    outer = simple.split("$", 1)[0]
    return outer.endswith("Test") or simple.endswith("Test")


def strip_test_suffix(simple: str) -> Optional[str]:
    """Strip exactly ONE trailing ``Test``.

    Deliberately *not* a greedy ``re.sub(r'Test.*$', '')``.  Math-30's gold class
    is literally named ``MannWhitneyUTest`` and its failing test class is
    ``MannWhitneyUTestTest``; a greedy strip yields ``MannWhitneyU`` and silently
    mislabels that bug as clean.  This single edge case is the whole difference
    between 53 and 54 naming_convention leaks.
    """
    if simple.endswith("Test") and len(simple) > len("Test"):
        return simple[: -len("Test")]
    return None


# --------------------------------------------------------------------------- #
# Structured view of one trigger_tests file
# --------------------------------------------------------------------------- #

class TriggerDoc:
    """One ``trigger_tests/<id>`` file, parsed into blocks."""

    def __init__(self, text: str):
        self.text = text
        self.lines = text.splitlines()
        self.failing_tests: List[Tuple[str, str]] = []
        self.frames: List[Dict[str, str]] = []
        self.exception_lines: List[str] = []
        self._parse()

    def _parse(self) -> None:
        for m in HDR_RE.finditer(self.text):
            self.failing_tests.append((m.group(1), m.group(2)))
        for m in FRAME_RE.finditer(self.text):
            src = m.group(3)
            file_, _, line = src.partition(":")
            self.frames.append(
                {
                    "class": m.group(1),
                    "method": m.group(2),
                    "source": src,
                    "file": file_,
                    "line": line,
                    "has_line": bool(line),
                }
            )
        for raw in self.lines:
            s = raw.strip()
            if not s or s.startswith("at ") or s.startswith("---"):
                continue
            if ELIDED_RE.match(raw):
                continue
            self.exception_lines.append(s)

    @property
    def test_classes(self) -> List[str]:
        seen, out = set(), []
        for cls, _ in self.failing_tests:
            if cls not in seen:
                seen.add(cls)
                out.append(cls)
        return out


# --------------------------------------------------------------------------- #
# Leak detection  (the frozen 口径 - single implementation, reused for JIRA)
# --------------------------------------------------------------------------- #

def detect_leak(text: str, gold_fqcns: List[str]) -> Dict:
    """Classify how much of the localization answer `text` gives away.

    Channels, strongest first:
      direct_stack       a stack frame names a gold class WITH file:line.
                         Solvable by pure regex; the answer is literally printed.
      naming_convention  a failing test class is ``<GoldClass>Test`` in the gold
                         package.  Solvable by pure regex (strip the suffix);
                         no frame needed.
      clean              neither.  A regex baseline must guess.

    Extra (recorded as diagnostics, NOT folded into leak_class, so the frozen
    34/53/18 partition stays comparable):
      gold_name_in_text  gold simple name appears as a whole word outside stack
                         frames - e.g. inside an exception *type*
                         (``BOBYQAOptimizer$PathIsExploredException``) or an
                         assertion message (``expected:<...Complex@98b00000>``).
                         Survives m2 masking, so it is reported separately.
    """
    doc = TriggerDoc(text)
    gold = set(gold_fqcns)
    gold_simple = {}
    for fq in gold_fqcns:
        gold_simple.setdefault(fq.rsplit(".", 1)[-1], []).append(fq)

    # --- channel 1: direct stack frames ---------------------------------- #
    direct_frames = []
    for fr in doc.frames:
        cls = fr["class"]
        # exact gold class, or an inner/nested class of one (`Gold$Inner`)
        owner = None
        if cls in gold:
            owner = cls
        else:
            for fq in gold:
                if cls.startswith(fq + "$"):
                    owner = fq
                    break
        if owner and fr["has_line"]:
            direct_frames.append(
                {"frame_class": cls, "gold_fqcn": owner, "source": fr["source"],
                 "inner_class": cls != owner}
            )

    # --- channel 2: naming convention ------------------------------------ #
    naming_pairs = []
    for cls in doc.test_classes:
        simple = cls.rsplit(".", 1)[-1]
        base = strip_test_suffix(simple.split("$", 1)[0])
        if base and base in gold_simple:
            pkg_test = cls.rsplit(".", 1)[0]
            for gfq in gold_simple[base]:
                naming_pairs.append(
                    {
                        "test_class": cls,
                        "gold_fqcn": gfq,
                        "package_match": pkg_test == gfq.rsplit(".", 1)[0],
                    }
                )

    # --- diagnostic: gold name outside stack frames ---------------------- #
    non_frame_lines = []
    for raw in doc.lines:
        s = raw.strip()
        if s.startswith("at ") or s.startswith("---") or ELIDED_RE.match(raw):
            continue
        if s:
            non_frame_lines.append(s)
    blob = "\n".join(non_frame_lines)
    name_hits = []
    for fq in gold_fqcns:
        simple = fq.rsplit(".", 1)[-1]
        # Whole-word only: `Fraction` must NOT match `FractionConversionException`,
        # so alphanumerics/underscore block a match.  `$` deliberately does NOT
        # block it: an exception type like `BOBYQAOptimizer$PathIsExploredException`
        # hands over the gold *outer* class name and its package, and that text
        # survives m2 masking (m2 keeps exception types by design).
        if re.search(r"(?<![A-Za-z0-9_$])" + re.escape(simple) + r"(?![A-Za-z0-9_])", blob):
            qualified = re.search(
                r"(?<![A-Za-z0-9_$])" + re.escape(simple) + r"\$(?=[A-Za-z0-9_])", blob
            )
            name_hits.append({
                "gold_fqcn": fq, "match": simple,
                "kind": "simple_name_via_inner_class" if qualified else "simple_name",
            })
        elif re.search(r"(?<![A-Za-z0-9_$])" + re.escape(fq) + r"(?![A-Za-z0-9_$])", blob):
            name_hits.append({"gold_fqcn": fq, "match": fq, "kind": "fqcn"})

    if direct_frames:
        leak_class = "direct_stack"
    elif naming_pairs:
        leak_class = "naming_convention"
    else:
        leak_class = "clean"

    return {
        "leak_class": leak_class,
        "leaks_gold": leak_class != "clean",
        "direct_stack_frames": direct_frames,
        "naming_pairs": naming_pairs,
        "naming_package_match": any(p["package_match"] for p in naming_pairs),
        "gold_name_in_text": name_hits,
        "n_frames": len(doc.frames),
        "n_frames_with_line": sum(1 for f in doc.frames if f["has_line"]),
        "n_failing_tests": len(doc.failing_tests),
    }


# --------------------------------------------------------------------------- #
# Masking: build the m1 / m2 variants
# --------------------------------------------------------------------------- #

def mask_m1(text: str, gold_fqcns: List[str]) -> str:
    """m1 = drop every stack frame that names a gold class (with file:line).

    Kills the ``direct_stack`` channel only.  The failing test class name is
    kept, so the ``naming_convention`` channel is *still live* in m1 - that is
    intentional: m1 is the ablation cell that isolates "how much of the score
    came from reading gold frames off the stack".
    """
    gold = set(gold_fqcns)
    out = []
    for raw in text.splitlines():
        m = re.match(r"^[ \t]*at[ \t]+([A-Za-z0-9_$.]+)\.[A-Za-z0-9_$<>]+\(([^)]*)\)[ \t]*$", raw)
        if m:
            cls = m.group(1)
            owner = cls if cls in gold else next(
                (fq for fq in gold if cls.startswith(fq + "$")), None
            )
            if owner and ":" in m.group(2):
                continue  # drop the leaking frame entirely
        out.append(raw)
    return _squeeze("\n".join(out))


def mask_m2(text: str, gold_fqcns: List[str]) -> str:
    """m2 = keep only exception types + messages.

    Drops ALL stack frames (``at ...``, ``Caused by:`` frames, ``... N more``)
    and ALL test class names, including the test method name.  This is the only
    mask that closes both regex-solvable channels, so it is the leak-free cell.

    Residual risk (measured, not assumed): an exception *type* or an assertion
    *message* can still name the gold class - see ``m2_residual`` in the report.
    """
    out = []
    idx = 0
    for raw in text.splitlines():
        s = raw.strip()
        if s.startswith("---"):
            idx += 1
            out.append("--- failing test #%d (test class and method redacted)" % idx)
            continue
        if s.startswith("at ") or ELIDED_RE.match(raw):
            continue
        if s.startswith("Caused by:"):
            # keep the causal exception type+message, drop its frames below
            out.append("Caused by: " + s[len("Caused by:"):].strip())
            continue
        if not s:
            out.append("")
            continue
        out.append(_redact_class_names(s))
    return _squeeze("\n".join(out))


TESTCLASS_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_$])([A-Za-z0-9_$]*Test)(?![A-Za-z0-9_$])")

EXC_LINE_RE = re.compile(
    r"^(?:Caused by:\s*)?((?:[A-Za-z0-9_$]+\.)+[A-Za-z0-9_$]+)(?::\s*(.*))?$"
)


def m2_info(masked: str) -> Dict:
    """Measure how much signal m2 actually leaves behind.

    m2 can be *too* thin: for a bare ``java.lang.NullPointerException`` with no
    message, the model gets an exception type and nothing else.  That is not a
    hard-but-fair localization problem, it is an unanswerable one.  Downstream
    needs to know which items are in that state before treating cell D as the
    headline number.
    """
    types: List[str] = []
    msg_chars = 0
    has_expected = False
    for raw in masked.splitlines():
        s = raw.strip()
        if not s or s.startswith("---"):
            continue
        m = EXC_LINE_RE.match(s)
        if not m:
            msg_chars += len(s)
            continue
        types.append(m.group(1))
        msg = m.group(2) or ""
        msg_chars += len(msg)
        if "expected:" in msg or "but was:" in msg:
            has_expected = True
    return {
        "m2_chars": len(masked),
        "m2_exception_types": sorted(set(types)),
        "m2_message_chars": msg_chars,
        "m2_has_assertion_values": has_expected,
        # no message text at all beyond the exception type name
        "m2_is_bare": msg_chars == 0,
    }


def _redact_class_names(line: str) -> str:
    """Blank out ``*Test`` class names inside retained message text."""
    return TESTCLASS_TOKEN_RE.sub("<test-class-redacted>", line)


def _squeeze(text: str) -> str:
    """Collapse >1 blank lines and strip trailing whitespace, deterministically."""
    lines = [l.rstrip() for l in text.splitlines()]
    out: List[str] = []
    for l in lines:
        if l == "" and out and out[-1] == "":
            continue
        out.append(l)
    while out and out[0] == "":
        out.pop(0)
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------- #
# Zero-LLM regex baseline (the number every agent score must be compared to)
# --------------------------------------------------------------------------- #

def baseline_predict(text: str) -> Optional[Dict]:
    """Predict the buggy FQCN from a problem statement using regexes only.

    Rule (fixed, no LLM, no repo access):
      1. Walk stack frames top-down; take the first frame that is in the app
         namespace (``org.apache.commons.math*``) and is not a test class.
      2. If no such frame exists, take the first failing test class, strip one
         trailing ``Test``, and rebuild the FQCN in that test's own package.
      3. Otherwise predict nothing.

    Returns {"fqcn":..., "rule":..., "rank_candidates":[...]} or None.
    """
    doc = TriggerDoc(text)

    ranked: List[str] = []
    for fr in doc.frames:
        cls = fr["class"]
        if not fr["has_line"]:
            continue
        if is_noise_frame(cls) or not is_app_class(cls) or is_test_class(cls):
            continue
        if cls not in ranked:
            ranked.append(cls)

    named: List[str] = []
    for cls in doc.test_classes:
        simple = cls.rsplit(".", 1)[-1]
        base = strip_test_suffix(simple.split("$", 1)[0])
        if base:
            fq = cls.rsplit(".", 1)[0] + "." + base
            if fq not in named:
                named.append(fq)

    if ranked:
        return {"fqcn": ranked[0], "rule": "topmost_app_frame",
                "candidates": ranked + [n for n in named if n not in ranked]}
    if named:
        return {"fqcn": named[0], "rule": "test_name_strip_suffix", "candidates": named}
    return None


def score_baseline(items: List[Dict], variant: str, subset: Optional[List[int]] = None) -> Dict:
    """Score the regex baseline on one problem-text variant.

    Three numbers, because conflating them is exactly how the "~82%" figure in
    the audit went wrong:

      accuracy_at_1     the baseline's rank-1 pick is a gold class.  THIS is the
                        number an agent score must be printed next to.
      accuracy_at_3     a gold class is inside the top-3 ranked candidates.
      oracle_ceiling    a gold class appears ANYWHERE in the regex-extractable
                        candidate set == "the answer is printed in the problem
                        text".  This is the leak rate, not a baseline score:
                        no rank-1 heuristic can reach it without an oracle.
    """
    text_key = variant
    hit1 = hit3 = oracle = miss = nopred = 0
    per_rule = {"topmost_app_frame": [0, 0], "test_name_strip_suffix": [0, 0]}
    misses, oracle_hit_ids, scored = [], [], 0
    for it in items:
        if subset is not None and it["bug_id"] not in subset:
            continue
        text = it.get("jira_text") if variant == "jira_text" else it["issue_variants"].get(text_key)
        if not text:
            continue
        scored += 1
        gold = set(it["gold_fqcns"])
        pred = baseline_predict(text)
        if pred is None:
            nopred += 1
            misses.append(it["bug_id"])
            continue
        cands = pred["candidates"]
        per_rule[pred["rule"]][1] += 1
        if pred["fqcn"] in gold:
            hit1 += 1
            per_rule[pred["rule"]][0] += 1
        else:
            misses.append(it["bug_id"])
        if any(c in gold for c in cands[:3]):
            hit3 += 1
        if any(c in gold for c in cands):
            oracle += 1
            oracle_hit_ids.append(it["bug_id"])
        else:
            miss += 1
    return {
        "variant": variant,
        "n": scored,
        "accuracy_at_1": round(hit1 / scored, 4) if scored else None,
        "accuracy_at_3": round(hit3 / scored, 4) if scored else None,
        "oracle_ceiling": round(oracle / scored, 4) if scored else None,
        "hits_at_1": hit1,
        "oracle_hits": oracle,
        "regex_unrecoverable": scored - oracle,
        "no_prediction": nopred,
        "by_rule": {k: {"hits_at_1": v[0], "n": v[1]} for k, v in per_rule.items()},
        "miss_ids_at_1": sorted(misses),
        "oracle_hit_ids": sorted(oracle_hit_ids),
    }


# --------------------------------------------------------------------------- #
# Dataset loading
# --------------------------------------------------------------------------- #

def load_active_bugs() -> Dict[int, Dict]:
    path = os.path.join(MATH_DIR, "active-bugs.csv")
    out = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            out[int(row["bug.id"])] = {
                "buggy_sha": row["revision.id.buggy"].strip(),
                "fixed_sha": row["revision.id.fixed"].strip(),
                "report_id": row["report.id"].strip(),
                "report_url": row["report.url"].strip(),
            }
    return out


def load_dir_layout() -> Dict[str, Tuple[str, str]]:
    """sha -> (src_dir, test_dir).  NO header row; keyed by revision.

    Math is a *mixed-layout* project: newer revisions use ``src/main/java``,
    the 22 oldest bugs (ids 85-106) use the legacy ``src/java``.  Hardcoding
    ``src/main/java`` silently produces gold paths that do not exist on disk
    for a fifth of the dataset.
    """
    path = os.path.join(MATH_DIR, "dir-layout.csv")
    out = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.reader(fh):
            if len(row) >= 3 and row[0]:
                out[row[0].strip()] = (row[1].strip(), row[2].strip())
    return out


def load_gold(bug_id: int) -> List[str]:
    path = os.path.join(MATH_DIR, "modified_classes", "%d.src" % bug_id)
    text, _ = read_text(path)
    return [l.strip() for l in text.splitlines() if l.strip()]


def fqcn_to_rel_path(fqcn: str, src_dir: str) -> str:
    return src_dir + "/" + fqcn.replace(".", "/") + ".java"


# --------------------------------------------------------------------------- #
# JIRA fetching (curl only; git protocol to github.com is dead on this host)
# --------------------------------------------------------------------------- #

def key_from_url(url: str) -> Optional[str]:
    m = re.search(r"/browse/([A-Z]+-\d+)", url)
    return m.group(1) if m else None


def curl_json(url: str, dest: str, timeout: int = 90) -> Dict:
    """Fetch `url` with curl -L --retry 3; one 30s-backoff retry on failure."""
    if shutil.which("curl") is None:
        return {"ok": False, "error": "curl not on PATH"}
    for attempt in (1, 2):
        cmd = [
            "curl", "-sS", "-L", "--retry", "3", "--max-time", str(timeout),
            "-o", dest, "-w", "%{http_code} %{size_download} %{content_type}", url,
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 30)
        except subprocess.TimeoutExpired:
            if attempt == 1:
                time.sleep(30)
                continue
            return {"ok": False, "error": "timeout after backoff retry", "url": url}
        parts = (proc.stdout or "").split()
        code = parts[0] if parts else "000"
        if proc.returncode == 0 and code == "200":
            return {
                "ok": True, "http_status": int(code), "url": url,
                "size": int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None,
                "content_type": parts[2] if len(parts) > 2 else None,
                "attempts": attempt, "via": "curl -L --retry 3",
            }
        err = (proc.stderr or "").strip()[:300]
        if attempt == 1:
            time.sleep(30)  # mandated backoff before the retry
            continue
        return {"ok": False, "error": err or ("http " + code), "http_status": code, "url": url}
    return {"ok": False, "error": "unreachable", "url": url}


def fetch_jira(report_id: str, url: str, cache_dir: str) -> Dict:
    """REST first, HTML page as fallback. Returns a provenance dict."""
    os.makedirs(cache_dir, exist_ok=True)
    rest_url = "https://issues.apache.org/jira/rest/api/2/issue/%s?fields=summary,description" % report_id
    dest = os.path.join(cache_dir, "rest_%s.json" % report_id)
    res = curl_json(rest_url, dest)
    if res.get("ok"):
        try:
            with open(dest, encoding="utf-8") as fh:
                payload = json.load(fh)
            fields = payload.get("fields") or {}
            return {
                "ok": True, "key": report_id, "url": url, "fetched_via": "rest_api",
                "http_status": res.get("http_status"),
                "summary": fields.get("summary") or "",
                "description": fields.get("description") or "",
                "attempts": res.get("attempts"), "via": res.get("via"),
            }
        except (ValueError, OSError) as exc:
            res = {"ok": False, "error": "rest payload unreadable: %s" % exc}

    # fallback: HTML browse page
    html_dest = os.path.join(cache_dir, "html_%s.html" % report_id)
    res2 = curl_json(url, html_dest, timeout=90)
    if res2.get("ok"):
        try:
            html, _ = read_text(html_dest)
        except OSError as exc:
            return {"ok": False, "key": report_id, "url": url, "error": str(exc)}
        m = re.search(r"<title>\s*(.*?)\s*</title>", html, re.S | re.I)
        desc = re.search(
            r'id="description-val".*?>(.*?)</div>', html, re.S | re.I
        )
        return {
            "ok": True, "key": report_id, "url": url, "fetched_via": "html_page",
            "http_status": res2.get("http_status"),
            "summary": (m.group(1).strip() if m else ""),
            "description": _strip_tags(desc.group(1)) if desc else "",
            "rest_error": res.get("error"), "attempts": res2.get("attempts"),
            "via": res2.get("via"),
        }
    return {
        "ok": False, "key": report_id, "url": url,
        "error": "rest: %s | html: %s" % (res.get("error"), res2.get("error")),
    }


def _strip_tags(html: str) -> str:
    txt = re.sub(r"<br\s*/?>", "\n", html, flags=re.I)
    txt = re.sub(r"</p>", "\n", txt, flags=re.I)
    txt = re.sub(r"<[^>]+>", "", txt)
    return (txt.replace("&lt;", "<").replace("&gt;", ">")
               .replace("&amp;", "&").replace("&quot;", '"').replace("&#39;", "'"))


def load_cached_jira(cache_dir: str, report_id: str) -> Optional[Dict]:
    """Read a previously fetched REST payload from the cache dir (offline-safe)."""
    dest = os.path.join(cache_dir, "rest_%s.json" % report_id)
    if not os.path.exists(dest):
        return None
    try:
        with open(dest, encoding="utf-8") as fh:
            payload = json.load(fh)
    except (ValueError, OSError):
        return None
    fields = payload.get("fields") or {}
    return {
        "ok": True, "key": report_id, "fetched_via": "rest_api_cache",
        "summary": fields.get("summary") or "",
        "description": fields.get("description") or "",
    }


# --------------------------------------------------------------------------- #
# Build
# --------------------------------------------------------------------------- #

def build(do_fetch_jira: bool, jira_ids: List[int], cache_dir: str) -> Tuple[Dict, List[str]]:
    notes: List[str] = []
    bugs = load_active_bugs()
    layout = load_dir_layout()

    missing = [i for i in BUG_IDS if i not in bugs]
    if missing:
        notes.append("active-bugs.csv missing ids: %s" % missing)

    enc_used = set()
    items: List[Dict] = []
    for bug_id in BUG_IDS:
        meta = bugs.get(bug_id, {})
        trig_path = os.path.join(MATH_DIR, "trigger_tests", str(bug_id))
        text, enc = read_text(trig_path)
        enc_used.add(enc)

        gold = load_gold(bug_id)
        sha = meta.get("buggy_sha", "")
        src_dir, test_dir = layout.get(sha, ("src/main/java", "src/test/java"))
        if sha and sha not in layout:
            notes.append("bug %d: buggy sha %s absent from dir-layout.csv" % (bug_id, sha))

        doc = TriggerDoc(text)
        leak = detect_leak(text, gold)

        m1 = mask_m1(text, gold)
        m2 = mask_m2(text, gold)

        # verify the masks actually did their job (self-check, per item)
        m1_leak = detect_leak(m1, gold)
        m2_leak = detect_leak(m2, gold)
        residual_m1_frames = [f for f in m1_leak["direct_stack_frames"]]
        residual_m2_frames = [f for f in m2_leak["direct_stack_frames"]]
        residual_m2_names = [h["match"] for h in m2_leak["gold_name_in_text"]]

        item = {
            "bug_id": bug_id,
            "project": PROJECT,
            "report_id": meta.get("report_id"),
            "report_url": meta.get("report_url"),
            "buggy_sha": sha,
            "fixed_sha": meta.get("fixed_sha"),
            "repo_layout": {"src_dir": src_dir, "test_dir": test_dir},
            "gold_fqcns": gold,
            "gold_rel_paths": [fqcn_to_rel_path(f, src_dir) for f in gold],
            "gold_simple_names": sorted({f.rsplit(".", 1)[-1] for f in gold}),
            "n_failing_tests": len(doc.failing_tests),
            "failing_tests": ["%s::%s" % (c, m) for c, m in doc.failing_tests],
            "issue_variants": {
                "trigger_raw": text,
                "trigger_masked_m1": m1,
                "trigger_masked_m2": m2,
            },
            "jira_text": None,
            "jira_meta": None,
            "leak_class": leak["leak_class"],
            "leak": {
                "leaks_gold": leak["leaks_gold"],
                "direct_stack_frames": leak["direct_stack_frames"],
                "naming_pairs": leak["naming_pairs"],
                "naming_package_match": leak["naming_package_match"],
                "gold_name_in_text": leak["gold_name_in_text"],
                "n_frames": leak["n_frames"],
                "n_frames_with_line": leak["n_frames_with_line"],
            },
            "mask_selfcheck": dict(
                {
                    "m1_still_has_gold_frames": bool(residual_m1_frames),
                    "m1_still_has_naming_leak": bool(m1_leak["naming_pairs"]),
                    "m1_leak_class_after_mask": m1_leak["leak_class"],
                    "m2_still_has_gold_frames": bool(residual_m2_frames),
                    "m2_residual_gold_mentions": residual_m2_names,
                    "m2_leak_class_after_mask": m2_leak["leak_class"],
                },
                **m2_info(m2),
            ),
        }

        # --- JIRA ---------------------------------------------------------- #
        if do_fetch_jira and bug_id in jira_ids:
            res = fetch_jira(item["report_id"], item["report_url"], cache_dir)
        elif bug_id in jira_ids:
            res = load_cached_jira(cache_dir, item["report_id"])
            if res:
                res["url"] = item["report_url"]
        else:
            res = None
        if res and res.get("ok"):
            summary = res.get("summary") or ""
            description = res.get("description") or ""
            jtext = (summary + "\n\n" + description).strip() + "\n"
            jleak = detect_leak(jtext, gold)
            item["jira_text"] = jtext
            item["jira_meta"] = {
                "key": res.get("key"),
                "url": res.get("url"),
                "fetched_via": res.get("fetched_via"),
                "http_status": res.get("http_status"),
                "summary": summary,
                "has_stack_frame": jleak["n_frames"] > 0,
                "leak_class": jleak["leak_class"],
                "leak": {
                    "direct_stack_frames": jleak["direct_stack_frames"],
                    "naming_pairs": jleak["naming_pairs"],
                    "gold_name_in_text": jleak["gold_name_in_text"],
                },
                "usable_as_clean_problem_text": jleak["leak_class"] == "clean"
                                                and not jleak["gold_name_in_text"],
            }
        elif res and not res.get("ok"):
            item["jira_meta"] = {"key": item["report_id"], "url": item["report_url"],
                                 "ok": False, "error": res.get("error")}
            notes.append("bug %d JIRA fetch failed: %s" % (bug_id, res.get("error")))

        items.append(item)

    if enc_used - {"utf-8"}:
        notes.append("non-utf8 trigger_tests encodings seen: %s" % sorted(enc_used - {"utf-8"}))

    doc_out = assemble(items, notes)
    return doc_out, notes


def carry_over_jira(new_items: List[Dict], old_doc: Optional[Dict]) -> int:
    """Keep already-fetched JIRA text when re-running offline (idempotency)."""
    if not old_doc:
        return 0
    old = {it["bug_id"]: it for it in old_doc.get("problems", [])}
    n = 0
    for it in new_items:
        cur = old.get(it["bug_id"])
        if not cur:
            continue
        if it["jira_text"] is None and cur.get("jira_text"):
            it["jira_text"] = cur["jira_text"]
            it["jira_meta"] = cur.get("jira_meta")
            n += 1
    return n


def assemble(items: List[Dict], notes: List[str]) -> Dict:
    from collections import Counter

    cls = Counter(it["leak_class"] for it in items)
    clean_ids = sorted(it["bug_id"] for it in items if it["leak_class"] == "clean")
    direct_ids = sorted(it["bug_id"] for it in items if it["leak_class"] == "direct_stack")
    naming_ids = sorted(it["bug_id"] for it in items if it["leak_class"] == "naming_convention")

    layout_mix = Counter(
        (it["repo_layout"]["src_dir"], it["repo_layout"]["test_dir"]) for it in items
    )
    naming_pkg_ok = sum(1 for it in items if it["leak"]["naming_package_match"])
    m2_residual = sorted(
        it["bug_id"] for it in items if it["mask_selfcheck"]["m2_residual_gold_mentions"]
    )
    m1_bad = sorted(it["bug_id"] for it in items if it["mask_selfcheck"]["m1_still_has_gold_frames"])
    m2_bad = sorted(it["bug_id"] for it in items if it["mask_selfcheck"]["m2_still_has_gold_frames"])
    m1_naming_retained = sorted(
        it["bug_id"] for it in items if it["mask_selfcheck"]["m1_still_has_naming_leak"]
    )
    m2_bare = sorted(it["bug_id"] for it in items if it["mask_selfcheck"]["m2_is_bare"])
    m2_assert = sorted(it["bug_id"] for it in items if it["mask_selfcheck"]["m2_has_assertion_values"])
    m1_class_after = Counter(it["mask_selfcheck"]["m1_leak_class_after_mask"] for it in items)
    m2_class_after = Counter(it["mask_selfcheck"]["m2_leak_class_after_mask"] for it in items)
    multi_gold = sorted(it["bug_id"] for it in items if len(it["gold_fqcns"]) > 1)
    jira_ids = sorted(it["bug_id"] for it in items if it.get("jira_text"))

    base_raw = score_baseline(items, "trigger_raw")
    base_m1 = score_baseline(items, "trigger_masked_m1")
    base_m2 = score_baseline(items, "trigger_masked_m2")
    base_clean_raw = score_baseline(items, "trigger_raw", subset=clean_ids)
    base_jira = score_baseline(items, "jira_text") if jira_ids else None

    # ---- reconciliation against the frozen audit numbers ------------------- #
    actual = {
        "total": len(items),
        "leak_total": cls["direct_stack"] + cls["naming_convention"],
        "direct_stack": cls["direct_stack"],
        "naming_convention": cls["naming_convention"],
        "clean": cls["clean"],
        "clean_ids": clean_ids,
    }
    recon = {"matches": [], "mismatches": []}
    for k in ("total", "leak_total", "direct_stack", "naming_convention", "clean"):
        entry = {"field": k, "expected_frozen": EXPECTED[k], "actual": actual[k]}
        (recon["matches"] if EXPECTED[k] == actual[k] else recon["mismatches"]).append(entry)
    exp_clean, act_clean = set(EXPECTED["clean_ids"]), set(clean_ids)
    recon["clean_ids_identical"] = exp_clean == act_clean
    recon["clean_ids_only_in_frozen_list"] = sorted(exp_clean - act_clean)
    recon["clean_ids_only_in_this_run"] = sorted(act_clean - exp_clean)
    recon["frozen_arithmetic_check"] = {
        "expected_direct_plus_naming": EXPECTED["direct_stack"] + EXPECTED["naming_convention"],
        "expected_leak_total": EXPECTED["leak_total"],
        "expected_leak_plus_clean": EXPECTED["leak_total"] + EXPECTED["clean"],
        "expected_total": EXPECTED["total"],
        "internally_consistent": (
            EXPECTED["direct_stack"] + EXPECTED["naming_convention"] == EXPECTED["leak_total"]
            and EXPECTED["leak_total"] + EXPECTED["clean"] == EXPECTED["total"]
        ),
    }

    meta = {
        "schema_version": SCHEMA_VERSION,
        "dataset": {
            "project": PROJECT,
            "n_problems": len(items),
            "bug_id_range": [min(BUG_IDS), max(BUG_IDS)],
            "source_dir": os.path.relpath(MATH_DIR, REPO_ROOT).replace(os.sep, "/"),
            "sources": {
                "problem_text": "trigger_tests/<id> (failing-test stdout = stack trace)",
                "gold_answer": "modified_classes/<id>.src (one FQCN per line)",
                "revisions": "active-bugs.csv (bug.id, revision.id.buggy, revision.id.fixed, report.id, report.url)",
                "path_mapping": "dir-layout.csv (buggy_sha -> src_dir, test_dir); keyed by sha, no header",
            },
            "repo_layout_mix": {
                "%s|%s" % k: v for k, v in sorted(layout_mix.items())
            },
            "multi_gold_bug_ids": multi_gold,
        },
        "field_glossary": {
            "bug_id": "Defects4J Math bug id (1..106).",
            "buggy_sha": "git revision to check out for this problem (active-bugs.csv col 2).",
            "fixed_sha": "the fix commit; NOT needed for localization, kept for traceability.",
            "repo_layout": "source/test roots for THIS revision. Bugs 85-106 use the legacy src/java layout.",
            "gold_fqcns": "ground truth: fully-qualified names of the classes the fix touched.",
            "gold_rel_paths": "gold_fqcns mapped to repo-relative .java paths via dir-layout.csv. This is what a localizer should be scored against.",
            "issue_variants.trigger_raw": "verbatim trigger_tests content. Leaks the answer for most bugs - use only for the regex-baseline column and the leak control group.",
            "issue_variants.trigger_masked_m1": "m1: gold-class file:line frames removed. Kills direct_stack; naming_convention is STILL live.",
            "issue_variants.trigger_masked_m2": "m2: all frames + test class/method names removed, exception type and message kept. The only mask that closes both regex-solvable channels.",
            "jira_text": "real Apache JIRA report (summary + description), present only for the sampled ids. Run leak detection before using it as a problem statement.",
            "leak_class": "direct_stack | naming_convention | clean (priority order).",
            "leak.direct_stack_frames": "the exact frames that hand over gold file:line.",
            "leak.naming_pairs": "test class -> gold FQCN mappings recovered by stripping one trailing 'Test'.",
            "leak.gold_name_in_text": "DIAGNOSTIC: gold simple name appearing outside stack frames (exception type or assertion message). Not part of leak_class; survives m2.",
            "mask_selfcheck": "per-item proof that the masks removed what they claim to remove.",
        },
        "leak_accounting": {
            "actual": actual,
            "frozen_expected": EXPECTED,
            "reconciliation": recon,
            "direct_stack_ids": direct_ids,
            "naming_convention_ids": naming_ids,
            "clean_ids": clean_ids,
            "naming_leaks_with_package_match": naming_pkg_ok,
            "m2_residual_gold_mention_ids": m2_residual,
            "mask_failures": {"m1_still_has_gold_frames": m1_bad, "m2_still_has_gold_frames": m2_bad},
            "after_m1": {
                "leak_class_distribution": dict(sorted(m1_class_after.items())),
                "naming_leak_retained_n": len(m1_naming_retained),
                "naming_leak_retained_ids": m1_naming_retained,
                "_comment": "m1 removes gold frames only; the naming channel is intentionally still live.",
            },
            "after_m2": {
                "leak_class_distribution": dict(sorted(m2_class_after.items())),
                "bare_no_message_ids": m2_bare,
                "bare_no_message_n": len(m2_bare),
                "has_assertion_values_n": len(m2_assert),
                "_comment": "bare = m2 left only an exception type with no message; those items are unanswerable, not hard. Exclude or flag them when reporting cell D.",
            },
        },
        "regex_baseline": {
            "definition": (
                "zero-LLM, zero-repo-access: (1) topmost stack frame in "
                "org.apache.commons.math* that is not a test class; else "
                "(2) first failing test class with one trailing 'Test' stripped, "
                "rebuilt in the test's own package. accuracy@1 = prediction is "
                "one of gold_fqcns."
            ),
            "on_trigger_raw_all106": base_raw,
            "on_trigger_masked_m1_all106": base_m1,
            "on_trigger_masked_m2_all106": base_m2,
            "on_trigger_raw_clean_subset": base_clean_raw,
            "on_jira_text_sample": base_jira,
        },
        "eval_cells": {
            "_comment": "Every reported localization number MUST state its cell and be printed next to the regex baseline for that same cell.",
            "cell_A_all106_raw": {
                "text": "issue_variants.trigger_raw", "n": len(items),
                "regex_baseline_acc1": base_raw["accuracy_at_1"],
                "purpose": "leak control group / upper bound of free information. NOT a headline number.",
            },
            "cell_B_clean18_raw": {
                "text": "issue_variants.trigger_raw", "n": len(clean_ids), "bug_ids": clean_ids,
                "regex_baseline_acc1": base_clean_raw["accuracy_at_1"],
                "purpose": "real, unmasked defect reports with no leaked answer. Small n (each item = 5.6pp) - always report with n.",
            },
            "cell_C_all106_m1": {
                "text": "issue_variants.trigger_masked_m1", "n": len(items),
                "regex_baseline_acc1": base_m1["accuracy_at_1"],
                "purpose": "ablation: isolates how much score came from reading gold frames off the stack.",
            },
            "cell_D_all106_m2": {
                "text": "issue_variants.trigger_masked_m2", "n": len(items),
                "regex_baseline_acc1": base_m2["accuracy_at_1"],
                "purpose": "PRIMARY leak-free cell: real failure signal, no regex-solvable answer.",
                "residual_caveat_ids": m2_residual,
            },
            "cell_E_jira_sample": {
                "text": "jira_text", "n": len(jira_ids), "bug_ids": jira_ids,
                "regex_baseline_acc1": base_jira["accuracy_at_1"] if base_jira else None,
                "purpose": "realistic human-written reports. Per-item leak check is MANDATORY before use - JIRA text names the gold class in prose for several bugs.",
            },
        },
        "notes": notes,
    }
    return {"meta": meta, "problems": items}


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #

def main(argv=None) -> int:
    # Windows consoles default to a legacy codepage; the report quotes Chinese
    # doc paths and would otherwise print mojibake.
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=OUT_PATH, help="output JSON path")
    ap.add_argument("--check", action="store_true", help="build + report, do not write")
    ap.add_argument("--fetch-jira", action="store_true",
                    help="hit issues.apache.org via curl (default: offline, reuse cache)")
    ap.add_argument("--jira-ids", default="",
                    help="comma-separated bug ids to attach JIRA text for (default: none)")
    ap.add_argument("--jira-cache",
                    default=os.path.join(tempfile.gettempdir(), "math_jira_cache"),
                    help="directory for raw JIRA HTTP artifacts. Defaults to the system "
                         "temp dir on purpose: the repo budget for this task is exactly "
                         "3 files, so never point this inside the repo unless you mean to "
                         "commit the raw HTTP payloads.")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    jira_ids = [int(x) for x in args.jira_ids.split(",") if x.strip()] if args.jira_ids else []

    old_doc = None
    if os.path.exists(args.out):
        try:
            with open(args.out, encoding="utf-8") as fh:
                old_doc = json.load(fh)
        except (ValueError, OSError):
            old_doc = None

    doc, notes = build(args.fetch_jira, jira_ids, args.jira_cache)
    # Carry-over must be verbatim and must NOT touch meta.notes, otherwise a
    # plain re-run would differ from the run that did the fetching and the
    # output would not be idempotent.  Provenance already lives in jira_meta.
    carried = carry_over_jira(doc["problems"], old_doc if not jira_ids else None)
    if carried:
        # meta was assembled before the carry-over, so rebuild it - otherwise
        # the jira cell would report n=0 while the items do carry jira_text.
        # notes are passed through unchanged so the output stays byte-stable.
        doc = assemble(doc["problems"], notes)
    if carried and not args.quiet:
        # stderr: keeps the stdout report (and the output file) byte-stable
        print("[jira] carried over %d previously fetched report(s)" % carried, file=sys.stderr)

    payload = json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n"

    if not args.check:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(payload)

    if not args.quiet:
        report(doc, args.out, wrote=not args.check, bytes_=len(payload.encode("utf-8")))
    return 0


def report(doc: Dict, out_path: str, wrote: bool, bytes_: int) -> None:
    la = doc["meta"]["leak_accounting"]
    act = la["actual"]
    rec = la["reconciliation"]
    rb = doc["meta"]["regex_baseline"]

    print("=" * 74)
    print("Math localization problem bank - %s (%d bytes)" % ("WROTE " + out_path if wrote else "CHECK ONLY", bytes_))
    print("=" * 74)
    print("problems: %d" % act["total"])
    print()
    print("--- leak classes (actual) ---")
    for k in ("direct_stack", "naming_convention", "clean"):
        print("  %-18s %3d" % (k, act[k]))
    print("  %-18s %3d" % ("leak_total", act["leak_total"]))
    print()
    print("--- reconciliation vs frozen audit (reademe/升级可行性 §4.0) ---")
    for e in rec["matches"]:
        print("  MATCH    %-18s expected=%-4s actual=%s" % (e["field"], e["expected_frozen"], e["actual"]))
    for e in rec["mismatches"]:
        print("  MISMATCH %-18s expected=%-4s actual=%s" % (e["field"], e["expected_frozen"], e["actual"]))
    print("  frozen arithmetic self-consistent: %s  (%d+%d=%d vs leak_total=%d; %d+%d=%d vs total=%d)" % (
        rec["frozen_arithmetic_check"]["internally_consistent"],
        EXPECTED["direct_stack"], EXPECTED["naming_convention"],
        rec["frozen_arithmetic_check"]["expected_direct_plus_naming"],
        EXPECTED["leak_total"],
        EXPECTED["leak_total"], EXPECTED["clean"],
        rec["frozen_arithmetic_check"]["expected_leak_plus_clean"], EXPECTED["total"]))
    print("  clean_ids identical: %s" % rec["clean_ids_identical"])
    if rec["clean_ids_only_in_frozen_list"]:
        print("    frozen list has, this run does NOT: %s" % rec["clean_ids_only_in_frozen_list"])
    if rec["clean_ids_only_in_this_run"]:
        print("    this run has, frozen list does NOT: %s" % rec["clean_ids_only_in_this_run"])
    print()
    print("--- clean ids (n=%d) ---" % act["clean"])
    print("  %s" % act["clean_ids"])
    print()
    print("--- zero-LLM regex baseline accuracy@1 (the number to beat) ---")
    for label, key in (("trigger_raw   all106", "on_trigger_raw_all106"),
                       ("masked_m1     all106", "on_trigger_masked_m1_all106"),
                       ("masked_m2     all106", "on_trigger_masked_m2_all106"),
                       ("trigger_raw   clean18", "on_trigger_raw_clean_subset"),
                       ("jira_text     sample", "on_jira_text_sample")):
        b = rb[key]
        if b is None:
            print("  %-22s (not fetched)" % label)
        else:
            print("  %-22s acc@1=%-7s acc@3=%-7s oracle_ceiling=%-7s n=%-4d rule_mix=%s" % (
                label, b["accuracy_at_1"], b["accuracy_at_3"], b["oracle_ceiling"], b["n"],
                {k: v["n"] for k, v in b["by_rule"].items()}))
    print()
    print("--- mask self-check ---")
    print("  m1 items still holding gold frames (must be none): %s" % (la["mask_failures"]["m1_still_has_gold_frames"] or "none"))
    print("  m2 items still holding gold frames (must be none): %s" % (la["mask_failures"]["m2_still_has_gold_frames"] or "none"))
    print("  m2 residual gold NAME mentions                   : %s" % (la["m2_residual_gold_mention_ids"] or "none"))
    print("  m1 naming leak retained (expected, by design)    : n=%d" % la["after_m1"]["naming_leak_retained_n"])
    print("  m2 leak_class after mask                         : %s" % la["after_m2"]["leak_class_distribution"])
    print("  m2 BARE (exception type only, no message)        : n=%d %s" % (
        la["after_m2"]["bare_no_message_n"], la["after_m2"]["bare_no_message_ids"] or ""))
    print("  m2 items with assertion expected/but-was values  : n=%d" % la["after_m2"]["has_assertion_values_n"])
    print()
    print("--- repo layout mix ---")
    for k, v in sorted(doc["meta"]["dataset"]["repo_layout_mix"].items()):
        print("  %-32s %d bugs" % (k, v))
    print()
    jira = [(it["bug_id"], it["jira_meta"]) for it in doc["problems"] if it.get("jira_meta")]
    print("--- JIRA sample (%d) ---" % len(jira))
    for bid, jm in jira:
        if jm.get("ok") is False:
            print("  bug %-4d FAILED: %s" % (bid, jm.get("error")))
        else:
            print("  bug %-4d %s via=%s http=%s leak_class=%-17s stack=%-5s clean_usable=%s" % (
                bid, jm.get("key"), jm.get("fetched_via"), jm.get("http_status"),
                jm.get("leak_class"), jm.get("has_stack_frame"),
                jm.get("usable_as_clean_problem_text")))
    if doc["meta"]["notes"]:
        print()
        print("--- notes ---")
        for n in doc["meta"]["notes"]:
            print("  * " + n)
    print("=" * 74)


if __name__ == "__main__":
    sys.exit(main())
