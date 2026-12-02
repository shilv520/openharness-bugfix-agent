#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""build_golden_v2.py — 真 Defect4J Lang golden set v2 建库脚本。

流程（每题）：
  codeload tarball 下载 buggy 源码 → git init+commit → git apply -R test.patch 植入隐藏测试
  → 整树 javac(-encoding ISO-8859-1) → MethodRunner 真跑触发方法（buggy 必须挂）
  → git apply -R src.patch（golden fix）→ 重编译重跑（golden 必须过）→ 回滚到 buggy+tests 状态。

产出：data/golden_v2/lang_v2.json + data/golden_v2/build_log.txt
依据：reademe/Defect4J落地可行性.md §4（Lang-1 端到端实证 recipe）。

用法：
  python scripts/build_golden_v2.py            # 候选题跑到 ≥10 有效
  python scripts/build_golden_v2.py --only 1 3 # 只跑指定题
  python scripts/build_golden_v2.py --force    # 无视已有结果重建
"""
import argparse
import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D4J = os.path.join(ROOT, "data", "defects4j", "framework", "projects")
LANG = os.path.join(D4J, "Lang")
OUT = os.path.join(ROOT, "data", "golden_v2")
REPOS = os.path.join(OUT, "repos")
TOOLS = os.path.join(OUT, "tools")
LOG_PATH = os.path.join(OUT, "build_log.txt")

JUNIT_JAR = os.path.join(D4J, "lib", "junit-4.12-hamcrest-1.3.jar")
LANG_LIBS = [os.path.join(LANG, "lib", n) for n in
             ("asm.jar", "cglib.jar", "commons-io.jar", "easymock.jar")]
TEST_CP_EXTRA = [JUNIT_JAR] + LANG_LIBS

# 候选：单类、lang3、触发测试简单；排除 deprecated {2,18,25,48}
CANDIDATES = [1, 3, 4, 5, 6, 7, 9, 10, 11, 12, 13, 14, 15, 16]
BACKUP = [8, 17, 19, 20, 21, 22, 23, 24, 26, 27]
TARGET = 10

CODELOAD = "https://codeload.github.com/apache/commons-lang/tar.gz/"

METHOD_RUNNER_SRC = r'''
import org.junit.runner.JUnitCore;
import org.junit.runner.Request;
import org.junit.runner.Result;
import org.junit.runner.notification.Failure;

public class MethodRunner {
    public static void main(String[] args) throws Exception {
        Class<?> clazz = Class.forName(args[0]);
        Request request = Request.method(clazz, args[1]);
        Result result = new JUnitCore().run(request);
        System.out.println("RUN=" + result.getRunCount() + " FAILURES=" + result.getFailureCount());
        for (Failure f : result.getFailures()) {
            System.out.println("FAILURE: " + f.getTestHeader());
            String msg = f.getMessage();
            if (msg != null) {
                msg = msg.replace('\r', ' ').replace('\n', ' ');
                if (msg.length() > 300) msg = msg.substring(0, 300);
                System.out.println("  MSG: " + msg);
            }
        }
        if (result.getRunCount() == 0) { System.out.println("ERROR: method not run"); System.exit(2); }
        System.exit(result.wasSuccessful() ? 0 : 1);
    }
}
'''

_log_f = None


def log(msg):
    line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    if _log_f:
        _log_f.write(line + "\n")
        _log_f.flush()


def run(cmd, cwd=None, timeout=300, env=None):
    """subprocess 无 shell；返回 (rc, out+err 截断文本)。"""
    e = dict(os.environ)
    e["TZ"] = "America/Los_Angeles"
    if env:
        e.update(env)
    p = subprocess.run(cmd, cwd=cwd, env=e, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, timeout=timeout)
    out = p.stdout.decode("utf-8", errors="replace")
    return p.returncode, out


def read_csv_rows(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return list(csv.DictReader(f))


def load_meta():
    bugs = {int(r["bug.id"]): r for r in read_csv_rows(os.path.join(LANG, "active-bugs.csv"))}
    layout = {}
    with open(os.path.join(LANG, "dir-layout.csv"), encoding="utf-8") as f:
        for row in csv.reader(f):
            if len(row) >= 3:
                layout[row[0]] = (row[1], row[2])
    return bugs, layout


def download_tarball(sha, dest_tgz, retries=3):
    # 用 curl 而不是 urllib：本机代理(127.0.0.1:7897)做 SSL MITM，
    # urllib 证书链验不过（CERTIFICATE_VERIFY_FAILED），curl 走系统信任库没问题
    # ——F3 的 prepare_math_repo.py 同路线已实证。
    url = CODELOAD + sha
    for att in range(retries):
        try:
            rc, out = run(["curl", "-sSL", "--retry", "3", "--max-time", "480",
                           "-o", dest_tgz, url], timeout=600)
            sz = os.path.getsize(dest_tgz) if os.path.exists(dest_tgz) else 0
            if rc == 0 and sz > 100_000:
                return sz
            log("  下载失败 att=%d rc=%s size=%dB %s" % (att + 1, rc, sz, out[-150:].strip()))
        except Exception as e:
            log("  下载失败 att=%d: %r" % (att + 1, e))
        if os.path.exists(dest_tgz):
            os.remove(dest_tgz)
        time.sleep(30)
    return 0


def extract_strip_top(tgz, dest_dir):
    os.makedirs(dest_dir, exist_ok=True)
    with tarfile.open(tgz, "r:gz") as tf:
        members = []
        top = None
        for m in tf.getmembers():
            if m.name.startswith("/") or ".." in m.name.split("/"):
                continue
            if m.issym() or m.islnk():
                continue
            parts = m.name.split("/", 1)
            top = parts[0]
            if len(parts) == 1:
                continue
            m.name = parts[1]
            members.append(m)
        tf.extractall(dest_dir, members=members)
    return top


def git(cwd, *args, timeout=120):
    cmd = ["git", "-c", "user.email=d4j@local", "-c", "user.name=d4j",
           "-c", "core.autocrlf=false"] + list(args)
    return run(cmd, cwd=cwd, timeout=timeout)


def parse_triggers(bug_id):
    """trigger_tests/<id> → [(class_fqcn, method), ...]（可能多个）。"""
    path = os.path.join(LANG, "trigger_tests", str(bug_id))
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    out = []
    for m in re.finditer(r"^---\s+([\w.$]+)::(\w+)\s*$", text, re.M):
        out.append((m.group(1), m.group(2)))
    return out, text


def patch_first_file(patch_path):
    with open(patch_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = re.match(r"^\+\+\+ b/(.+?)\s*$", line)
            if m:
                return m.group(1).replace("\\", "/")
    return None


def javac_tree(repo, src_dir, out_dir, encoding="ISO-8859-1"):
    srcs = []
    for dp, _, fns in os.walk(os.path.join(repo, src_dir)):
        for fn in fns:
            if fn.endswith(".java"):
                rel = os.path.relpath(os.path.join(dp, fn), repo).replace("\\", "/")
                srcs.append(rel)
    if not srcs:
        return 1, "no sources under %s" % src_dir
    argfile = os.path.join(repo, "_srcs.txt")
    with open(argfile, "w", encoding="ascii", errors="replace") as f:
        f.write("\n".join('"%s"' % s for s in srcs))
    rc, out = run(["javac", "-nowarn", "-encoding", encoding, "-d", out_dir,
                   "@_srcs.txt"], cwd=repo, timeout=600)
    os.remove(argfile)
    return rc, out


def javac_tests(repo, test_dir, test_files, out_dir):
    cp = ";".join(["classes", out_dir] + TEST_CP_EXTRA)
    cmd = ["javac", "-nowarn", "-encoding", "ISO-8859-1", "-cp", cp,
           "-sourcepath", test_dir, "-d", out_dir] + test_files
    return run(cmd, cwd=repo, timeout=600)


def run_method(repo, cls, method):
    cp = ";".join([TOOLS, "classes", "test-classes"] + TEST_CP_EXTRA)
    rc, out = run(["java", "-Duser.timezone=America/Los_Angeles", "-cp", cp,
                   "MethodRunner", cls, method], cwd=repo, timeout=180)
    return rc, out


def build_one(bug_id, bugs_meta, layout, force=False):
    meta = bugs_meta.get(bug_id)
    if not meta:
        return {"bug_id": "Lang-%d" % bug_id, "valid": False, "reason": "not in active-bugs.csv"}
    sha = meta["revision.id.buggy"]
    src_dir, test_dir = layout.get(sha, ("src/main/java", "src/test/java"))
    repo_name = "Lang-%d" % bug_id
    repo = os.path.join(REPOS, repo_name)
    res = {"bug_id": repo_name, "sha": sha, "repo_dir": os.path.relpath(repo, ROOT).replace("\\", "/"),
           "src_dir": src_dir, "test_dir": test_dir, "valid": False}

    if os.path.exists(repo) and force:
        shutil.rmtree(repo, ignore_errors=True)

    t0 = time.time()
    if not os.path.exists(os.path.join(repo, ".git")):
        if os.path.exists(repo):
            shutil.rmtree(repo, ignore_errors=True)
        os.makedirs(os.path.join(REPOS, ".tmp"), exist_ok=True)
        tgz = os.path.join(REPOS, ".tmp", "%s.tar.gz" % repo_name)
        sz = download_tarball(sha, tgz)
        if not sz:
            res["reason"] = "download failed"
            return res
        extract_strip_top(tgz, repo)
        os.remove(tgz)
        log("  %s 下载+解包 %dB" % (repo_name, sz))
        rc, out = git(repo, "init", "-q")
        if rc: res["reason"] = "git init: " + out[:200]; return res
        rc, out = git(repo, "add", "-A", timeout=300)
        if rc: res["reason"] = "git add: " + out[:200]; return res
        rc, out = git(repo, "commit", "-qm", "pristine buggy", timeout=300)
        if rc: res["reason"] = "git commit: " + out[:200]; return res

    # 植入隐藏测试（幂等：先 checkout 干净再打；--ignore-whitespace：
    # 部分官方 patch 与 tarball 源码有空白符差异，严格匹配会拒绝——Lang-3 实证）
    git(repo, "checkout", "-f", "--", ".")
    test_patch = os.path.join(LANG, "patches", "%d.test.patch" % bug_id)
    if os.path.getsize(test_patch) == 0:
        res["reason"] = "官方 test.patch 为空（无隐藏测试可植入），排除"
        return res
    rc, out = run(["git", "apply", "-R", "-p1", "--ignore-whitespace", test_patch], cwd=repo)
    if rc:
        # 可能已打过（断点续传重跑）：正向 --check 能过 = 树上已是植入态
        rc2, _ = run(["git", "apply", "-p1", "--ignore-whitespace", "--check", test_patch], cwd=repo)
        if rc2:
            res["reason"] = "test.patch apply fail: " + out[:300]
            return res
    rc, out = git(repo, "add", "-A", timeout=300)
    rc, out = git(repo, "commit", "-qm", "buggy+tests", timeout=300)
    buggy_tests_commit = None
    rc, out = git(repo, "rev-parse", "HEAD")
    if rc == 0:
        buggy_tests_commit = out.strip()

    triggers, trigger_text = parse_triggers(bug_id)
    if not triggers:
        res["reason"] = "no triggers parsed"
        return res
    res["triggers"] = ["%s::%s" % t for t in triggers]

    # 整树编译（main）
    shutil.rmtree(os.path.join(repo, "classes"), ignore_errors=True)
    rc, out = javac_tree(repo, src_dir, "classes")
    if rc:
        res["reason"] = "main compile fail: " + out[-500:]
        return res

    # 编译触发测试类（-sourcepath 自动带依赖）
    test_files = []
    for cls, _m in triggers:
        rel = test_dir + "/" + cls.replace(".", "/") + ".java"
        if not os.path.exists(os.path.join(repo, *rel.split("/"))):
            res["reason"] = "test file missing: " + rel
            return res
        if rel not in test_files:
            test_files.append(rel)
    shutil.rmtree(os.path.join(repo, "test-classes"), ignore_errors=True)
    rc, out = javac_tests(repo, test_dir, test_files, "test-classes")
    if rc:
        res["reason"] = "test compile fail: " + out[-500:]
        return res

    # buggy 必须挂：所有触发方法都要 FAIL(exit 1)
    buggy_results = []
    for cls, m in triggers:
        rc, out = run_method(repo, cls, m)
        buggy_results.append({"method": "%s::%s" % (cls, m), "exit": rc,
                              "tail": out.strip().splitlines()[-3:] if out.strip() else []})
        if rc != 1:
            res["reason"] = "buggy 未挂: %s::%s exit=%d %s" % (cls, m, rc, out[-300:])
            res["buggy_results"] = buggy_results
            return res
    res["buggy_all_fail"] = True

    # golden fix → 重编译 → 必须过（--ignore-whitespace 同上；
    # 注意 src.patch 可能已打过一次又 checkout 回来了，此处树必是 buggy 态）
    src_patch = os.path.join(LANG, "patches", "%d.src.patch" % bug_id)
    rc, out = run(["git", "apply", "-R", "-p1", "--ignore-whitespace", src_patch], cwd=repo)
    if rc:
        res["reason"] = "src.patch apply fail: " + out[:300]
        git(repo, "checkout", "-f", "--", ".")
        return res
    rc, out = javac_tree(repo, src_dir, "classes")
    if rc:
        res["reason"] = "golden compile fail: " + out[-500:]
        git(repo, "checkout", "-f", "--", ".")
        return res
    golden_ok = True
    golden_results = []
    for cls, m in triggers:
        rc, out = run_method(repo, cls, m)
        golden_results.append({"method": "%s::%s" % (cls, m), "exit": rc})
        if rc != 0:
            golden_ok = False
    if not golden_ok:
        res["reason"] = "golden 未过: " + json.dumps(golden_results)
        git(repo, "checkout", "-f", "--", ".")
        return res

    # 回滚到 buggy+tests（golden 未提交，checkout 即回滚）
    git(repo, "checkout", "-f", "--", ".")
    # classes/test-classes 留在 buggy 编译态无所谓，裁判会重编译

    buggy_file = patch_first_file(src_patch)
    modified = [l.strip() for l in open(os.path.join(LANG, "modified_classes", "%d.src" % bug_id),
                                        encoding="utf-8").read().splitlines() if l.strip()]
    issue_text = ("Bug report (trigger test failure stack, from Defect4J Lang-%d):\n" % bug_id
                  + trigger_text.strip()
                  + "\n\nModified class(es): " + ", ".join(modified))
    res.update({
        "valid": True,
        "buggy_file": buggy_file,
        "modified_classes": modified,
        "test_classes": sorted({c for c, _ in triggers}),
        "trigger_methods": ["%s::%s" % t for t in triggers],
        "issue_text": issue_text,
        "gold_patch": os.path.relpath(src_patch, ROOT).replace("\\", "/"),
        "buggy_tests_commit": buggy_tests_commit,
        "build_seconds": round(time.time() - t0, 1),
    })
    return res


def ensure_method_runner():
    os.makedirs(TOOLS, exist_ok=True)
    src = os.path.join(TOOLS, "MethodRunner.java")
    with open(src, "w", encoding="utf-8") as f:
        f.write(METHOD_RUNNER_SRC)
    rc, out = run(["javac", "-cp", JUNIT_JAR, "-d", TOOLS, src], timeout=120)
    if rc:
        log("MethodRunner 编译失败: " + out)
        return False
    return True


def main():
    global _log_f
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", type=int, nargs="*", default=None)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    os.makedirs(REPOS, exist_ok=True)
    _log_f = open(LOG_PATH, "a", encoding="utf-8")
    log("==== build_golden_v2 start (force=%s) ====" % args.force)

    if not os.path.exists(JUNIT_JAR):
        log("FATAL: junit jar 不存在 " + JUNIT_JAR)
        return 1
    if not ensure_method_runner():
        return 1

    bugs_meta, layout = load_meta()

    out_path = os.path.join(OUT, "lang_v2.json")
    existing = {"bugs": []}
    if os.path.exists(out_path) and not args.force:
        try:
            existing = json.load(open(out_path, encoding="utf-8"))
        except Exception:
            existing = {"bugs": []}
    done = {b["bug_id"]: b for b in existing.get("bugs", []) if b.get("valid")}

    if args.only:
        queue = args.only
    else:
        queue = CANDIDATES + BACKUP

    results = list(done.values())
    for bug_id in queue:
        name = "Lang-%d" % bug_id
        if name in done and not args.force:
            log("%s 已验证，跳过" % name)
            continue
        if len([r for r in results if r.get("valid")]) >= TARGET and not args.only:
            log("已达目标 %d 有效题，停止（剩余候选不跑）" % TARGET)
            break
        log("== 构建 %s ==" % name)
        try:
            r = build_one(bug_id, bugs_meta, layout, force=args.force)
        except subprocess.TimeoutExpired as e:
            r = {"bug_id": name, "valid": False, "reason": "timeout: %r" % e}
        except Exception as e:
            r = {"bug_id": name, "valid": False, "reason": "exception: %r" % e}
        log("   → valid=%s %s" % (r.get("valid"), r.get("reason", "")))
        results = [x for x in results if x["bug_id"] != name] + [r]
        # 每题落盘一次，中途崩了不丢
        payload = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                   "project": "Lang", "target": TARGET,
                   "valid_count": len([x for x in results if x.get("valid")]),
                   "bugs": results}
        tmp = out_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
        os.replace(tmp, out_path)

    valid = [x for x in results if x.get("valid")]
    log("==== 完成：有效 %d/%d 目标 %d ====" % (len(valid), len(results), TARGET))
    for x in results:
        log("  %s valid=%s %s" % (x["bug_id"], x.get("valid"), x.get("reason", "")))
    return 0 if len(valid) >= TARGET or args.only else 2


if __name__ == "__main__":
    sys.exit(main())
