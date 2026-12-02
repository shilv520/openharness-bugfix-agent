#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""prepare_math_repo.py — download Apache commons-math buggy-revision sources (task F3).

Repo-level localization eval: fetch real source trees for 30 Defects4J Math bugs
(18 leak-free + 12 leaked controls), verify each gold modified class exists in
the tree, and emit data/repos/math/manifest.json for downstream F5/F6/F7.

Network facts (reademe/升级可行性_repo定位与自主循环.md §4.0):
  - git protocol to github.com is DEAD (TLS unexpected eof) -> no git clone
  - https://codeload.github.com/apache/commons-math/tar.gz/<sha> streams 200 (~47KB/s)
  - so: curl -L --retry 3, plus script-level 30s-backoff retries; failures are
    recorded honestly in the manifest (verified=false) and the run continues.

Resume-safe: entries already verified in manifest.json are skipped unless --force.
The manifest is rewritten atomically after every bug, so a crash loses nothing.

Usage:
  python scripts/prepare_math_repo.py                 # all 30 bugs
  python scripts/prepare_math_repo.py --bugs 1,2,10   # subset
  python scripts/prepare_math_repo.py --force         # re-download verified ones too
"""

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MATH_META = ROOT / "data" / "defects4j" / "framework" / "projects" / "Math"
REPOS_ROOT = ROOT / "data" / "repos" / "math"
TMP_DIR = REPOS_ROOT / ".tmp"
MANIFEST_PATH = REPOS_ROOT / "manifest.json"
CODELOAD_URL = "https://codeload.github.com/apache/commons-math/tar.gz/{sha}"

# 18 leak-free (clean) + 12 leaked controls, per full-corpus leak audit
CLEAN_BUGS = [10, 12, 29, 33, 42, 50, 64, 65, 66, 68, 71, 74, 76, 83, 87, 88, 102, 106]
LEAKED_BUGS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 13, 14]
DEFAULT_BUGS = sorted(set(CLEAN_BUGS) | set(LEAKED_BUGS))

MIN_TARBALL_BYTES = 200 * 1024  # anything smaller is an error page, not a source tree


def log(msg):
    print("[%s] %s" % (datetime.now().strftime("%H:%M:%S"), msg), flush=True)


def load_bug_shas():
    """bug_id -> (buggy_sha, fixed_sha) from active-bugs.csv (col2 = revision.id.buggy)."""
    shas = {}
    with open(MATH_META / "active-bugs.csv", newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        next(reader)  # header: bug.id,revision.id.buggy,...
        for row in reader:
            if row:
                shas[int(row[0])] = row[1]
    return shas


def load_dir_layout():
    """sha -> src_main_dir from dir-layout.csv (sha,src/test layout per revision)."""
    layout = {}
    with open(MATH_META / "dir-layout.csv", newline="", encoding="utf-8") as f:
        for row in csv.reader(f):
            if row and len(row) >= 2:
                layout[row[0]] = row[1]
    return layout


def load_gold_fqcns(bug_id):
    """FQCNs from modified_classes/<id>.src, one per line."""
    path = MATH_META / "modified_classes" / ("%d.src" % bug_id)
    with open(path, encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]


def load_manifest():
    if MANIFEST_PATH.exists():
        try:
            with open(MANIFEST_PATH, encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError) as exc:
            log("WARN: cannot read manifest (%s), starting fresh" % exc)
    return {}


def save_manifest(manifest):
    tmp = MANIFEST_PATH.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, MANIFEST_PATH)


def download_tarball(sha, dest_tgz, attempts=3, backoff=30):
    """curl -L --retry 3; script-level attempts with `backoff` seconds between."""
    url = CODELOAD_URL.format(sha=sha)
    for attempt in range(1, attempts + 1):
        log("  download attempt %d/%d: %s" % (attempt, attempts, url))
        cmd = [
            "curl", "-L", "--retry", "3", "--retry-delay", "5",
            "--connect-timeout", "30", "--max-time", "1800",
            "-o", str(dest_tgz), url,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        size = dest_tgz.stat().st_size if dest_tgz.exists() else 0
        if proc.returncode == 0 and size >= MIN_TARBALL_BYTES:
            log("  downloaded %.2f MB" % (size / 1e6))
            return True
        log("  attempt %d FAILED rc=%s size=%d err=%s"
            % (attempt, proc.returncode, size, proc.stderr.strip()[-200:]))
        dest_tgz.unlink(missing_ok=True)
        if attempt < attempts:
            log("  backing off %ds" % backoff)
            time.sleep(backoff)
    return False


def extract_tarball(tgz, dest_dir):
    """Extract, stripping the tarball's single top-level directory."""
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True)
    with tarfile.open(tgz, "r:gz") as tf:
        members = []
        for m in tf.getmembers():
            # strip top-level dir (e.g. apache-commons-math-<sha>/)
            parts = m.name.split("/", 1)
            if len(parts) < 2 or not parts[1]:
                continue
            name = parts[1]
            segs = name.split("/")
            if name.startswith("/") or ".." in segs:
                continue
            if m.issym() or m.islnk():
                continue  # source trees don't need links; skip for safety
            m.name = name
            members.append(m)
        tf.extractall(dest_dir, members=members)
    return len(members)


def fqcn_candidates(fqcn, src_dir):
    """Full mapping first, then trailing-segment-stripped (inner/anonymous classes)."""
    parts = fqcn.split(".")
    cands = []
    for i in range(len(parts), 0, -1):
        cands.append(src_dir + "/" + "/".join(parts[:i]) + ".java")
    return cands


def verify_bug(dest_dir, gold_fqcns, src_dir):
    """Return (gold_files, missing_fqcns) — relative POSIX paths that exist."""
    gold_files, missing = [], []
    for fqcn in gold_fqcns:
        found = None
        for rel in fqcn_candidates(fqcn, src_dir):
            if (dest_dir / Path(rel)).is_file():
                found = rel
                break
        if found:
            gold_files.append(found)
        else:
            missing.append(fqcn)
    return gold_files, missing


def process_bug(bug_id, sha, src_dir, manifest, args):
    entry = {
        "sha": sha,
        "repo_dir": "data/repos/math/%d" % bug_id,
        "gold_fqcns": load_gold_fqcns(bug_id),
        "gold_files": [],
        "verified": False,
        "downloaded_at": None,
        "group": "clean" if bug_id in CLEAN_BUGS else "leaked",
    }
    dest_dir = REPOS_ROOT / str(bug_id)
    tgz = TMP_DIR / ("bug%d.tar.gz" % bug_id)

    if not download_tarball(sha, tgz, attempts=args.attempts, backoff=args.backoff):
        entry["error"] = "download failed after %d attempts" % args.attempts
        manifest[str(bug_id)] = entry
        save_manifest(manifest)
        return entry

    try:
        n = extract_tarball(tgz, dest_dir)
        log("  extracted %d entries -> %s" % (n, dest_dir.relative_to(ROOT)))
    except (tarfile.TarError, OSError) as exc:
        entry["error"] = "extract failed: %s" % exc
        manifest[str(bug_id)] = entry
        save_manifest(manifest)
        return entry
    finally:
        tgz.unlink(missing_ok=True)

    entry["downloaded_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    gold_files, missing = verify_bug(dest_dir, entry["gold_fqcns"], src_dir)
    entry["gold_files"] = gold_files
    entry["verified"] = not missing
    if missing:
        entry["error"] = "gold files not found: %s" % ", ".join(missing)
    log("  verified %d/%d gold files (src_dir=%s)" % (len(gold_files), len(entry["gold_fqcns"]), src_dir))
    manifest[str(bug_id)] = entry
    save_manifest(manifest)
    return entry


def already_done(manifest, bug_id):
    """True if manifest says verified AND gold files still exist on disk."""
    entry = manifest.get(str(bug_id))
    if not entry or not entry.get("verified"):
        return False
    dest = ROOT / entry["repo_dir"]
    return all((dest / Path(rel)).is_file() for rel in entry.get("gold_files", []))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bugs", default=None, help="comma-separated bug ids (default: all 30)")
    ap.add_argument("--force", action="store_true", help="re-download even if verified")
    ap.add_argument("--attempts", type=int, default=3, help="script-level download attempts")
    ap.add_argument("--backoff", type=int, default=30, help="seconds between attempts")
    args = ap.parse_args()

    bugs = DEFAULT_BUGS
    if args.bugs:
        bugs = sorted({int(x) for x in args.bugs.split(",") if x.strip()})

    shas = load_bug_shas()
    layout = load_dir_layout()
    REPOS_ROOT.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    manifest = load_manifest()

    total = len(bugs)
    skipped = ok = failed = 0
    for i, bug_id in enumerate(bugs, 1):
        if bug_id not in shas:
            log("[%d/%d] bug %d: NOT in active-bugs.csv, marking failed" % (i, total, bug_id))
            manifest.setdefault(str(bug_id), {
                "sha": None, "repo_dir": None, "gold_fqcns": [], "gold_files": [],
                "verified": False, "downloaded_at": None, "error": "bug id not in active-bugs.csv",
            })
            save_manifest(manifest)
            failed += 1
            continue
        sha = shas[bug_id]
        src_dir = layout.get(sha)
        if src_dir is None:
            log("[%d/%d] bug %d: sha %s NOT in dir-layout.csv" % (i, total, bug_id, sha[:9]))
            failed += 1
            continue
        if not args.force and already_done(manifest, bug_id):
            log("[%d/%d] bug %d: already verified, skipping" % (i, total, bug_id))
            skipped += 1
            ok += 1
            continue
        log("[%d/%d] bug %d sha %s src_dir=%s" % (i, total, bug_id, sha[:9], src_dir))
        entry = process_bug(bug_id, sha, src_dir, manifest, args)
        if entry.get("verified"):
            ok += 1
        else:
            failed += 1
            log("[%d/%d] bug %d FAILED: %s" % (i, total, bug_id, entry.get("error")))

    clean_ok = sum(1 for b in CLEAN_BUGS
                   if b in bugs and manifest.get(str(b), {}).get("verified"))
    log("=" * 60)
    log("DONE total=%d verified=%d failed=%d skipped=%d | clean verified=%d/%d"
        % (total, ok, failed, skipped, clean_ok, len([b for b in CLEAN_BUGS if b in bugs])))
    log("manifest: %s" % MANIFEST_PATH)
    return 0


if __name__ == "__main__":
    sys.exit(main())
