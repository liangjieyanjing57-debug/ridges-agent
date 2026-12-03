"""Local copy of the sample verifier's rules (tests/test.sh), for offline checks only; not part of the agent.

usage: python verify.py <task_dir> <app_dir> <patch_file>

Follows tests/test.sh as closely as a local machine allows:
- the patch must pass `git apply --check` and touch only regression_tests/;
- each cell copies one variant of the library to <work>/src and the suite to <work>/regression_tests, and runs
  `timeout -k 5 60 ... python -m pytest <work>/regression_tests -q -p no:cacheprovider -c /dev/null
  --rootdir=<work> --junitxml=<work>/out/junit.xml` with HOME and TMPDIR in <work>/tmp, PYTHONHASHSEED=0,
  PYTHONDONTWRITEBYTECODE=1 and PYTHONPATH=<work>/src, as the user nobody when that is possible;
- only exit code 0 or 1 is a verdict (a timeout, a collection error or "no tests ran" is not), and a cell
  counts only if it collected exactly the same tests as the original;
- original and decoys must have no failures or errors; each mutant must have at least one.
"""
import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET


def sh(cmd, cwd=None, timeout=120):
    p = subprocess.run(cmd, cwd=cwd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    return p.returncode, p.stdout.decode("utf-8", "replace")


def runner_prefix(python):
    """Run cells as nobody, like the grader, when this machine allows it and nobody can run this Python."""
    if subprocess.run(["id", "-u", "nobody"], capture_output=True).returncode != 0:
        return None
    probe = [python, "-c", "import pytest"]
    if os.geteuid() == 0 and shutil.which("su"):
        prefix = ["su", "-s", "/bin/bash", "nobody", "-c"]
    elif shutil.which("sudo") and subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0:
        prefix = ["sudo", "-n", "-u", "nobody", "bash", "-c"]
    else:
        return None
    test = subprocess.run(prefix + [shlex.join(probe)], capture_output=True, cwd="/")
    return prefix if test.returncode == 0 else None


def as_root(cmd):
    if os.geteuid() == 0:
        return subprocess.run(cmd, capture_output=True)
    return subprocess.run(["sudo", "-n"] + cmd, capture_output=True)


def cell_counts(junit):
    """(tests, failures, errors, sha256 of the sorted 'classname::name' ids) or None."""
    try:
        root = ET.parse(junit).getroot()
        suite = root if root.tag == "testsuite" else root.find("testsuite")
        ids = sorted(f"{tc.get('classname') or ''}::{tc.get('name') or ''}" for tc in suite.iter("testcase"))
        return (int(suite.get("tests")), int(suite.get("failures")), int(suite.get("errors")),
                hashlib.sha256("\n".join(ids).encode()).hexdigest())
    except Exception:
        return None


def run_cell(work, pkg_src, imp, suite_dir, prefix):
    # A fresh directory per cell: files the suite wrote as nobody cannot be removed by a non-root caller.
    os.makedirs(os.path.join(work, "tmp"))
    os.makedirs(os.path.join(work, "out"))
    dest = os.path.join(work, "src", os.path.basename(pkg_src))
    if os.path.isdir(pkg_src):
        shutil.copytree(pkg_src, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    else:
        os.makedirs(os.path.dirname(dest))
        shutil.copy(pkg_src, dest)
    shutil.copytree(suite_dir, os.path.join(work, "regression_tests"))
    if prefix:
        as_root(["chmod", "-R", "a+rX,go-w", os.path.join(work, "src"), os.path.join(work, "regression_tests")])
        as_root(["chown", "-R", "nobody", os.path.join(work, "tmp"), os.path.join(work, "out")])
        d = work
        while len(d) > 1 and not os.path.samefile(d, tempfile.gettempdir()):  # nobody must reach the cell
            as_root(["chmod", "o+rx", d])
            d = os.path.dirname(d)
    py = sys.executable
    check = subprocess.run([py, "-c", f"import {imp}, sys; sys.exit(0 if {imp}.__file__.startswith({work + '/src/'!r}) else 7)"],
                           env={"PATH": os.environ["PATH"], "PYTHONPATH": os.path.join(work, "src")}, cwd=work,
                           capture_output=True)
    if check.returncode != 0:
        return "noload", None
    cmd = (f"cd {work} && HOME={work}/tmp TMPDIR={work}/tmp PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 "
           f"PYTHONPATH={work}/src {py} -m pytest {work}/regression_tests -q -p no:cacheprovider -c /dev/null "
           f"--rootdir={work} --junitxml={work}/out/junit.xml")
    full = ["timeout", "-k", "5", "60"] + (prefix + [cmd] if prefix else ["bash", "-c", cmd])
    rc = subprocess.run(full, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    if prefix:
        as_root(["pkill", "-9", "-u", "nobody"])
    return rc, cell_counts(os.path.join(work, "out", "junit.xml"))


def main(task_dir, app_dir, patch):
    task_dir, app_dir, patch = (os.path.abspath(x) for x in (task_dir, app_dir, patch))
    envs = dict(l.strip().split("=", 1) for l in open(os.path.join(task_dir, "tests/sample.env")) if "=" in l)
    imp = envs["IMPORT_NAME"]
    mutants = envs["MUTANTS"].strip('"').split()
    decoys = envs["DECOYS"].strip('"').split()
    tmp = tempfile.mkdtemp(prefix="verify_")
    os.chmod(tmp, 0o755)
    try:
        base = os.path.join(tmp, "base")
        shutil.copytree(app_dir, base, ignore=shutil.ignore_patterns("regression_tests", "__pycache__"))
        os.makedirs(os.path.join(base, "regression_tests"), exist_ok=True)
        if not open(patch).read().strip():
            print("PATCH EMPTY REWARD=0")
            return
        rc, out = sh(f"git apply --check {patch}", cwd=base)
        if rc != 0:
            print("PATCH CHECK FAILED", out[:500], "REWARD=0")
            return
        rc, out = sh(f"git apply --numstat {patch}", cwd=base)
        bad = [l.split("\t")[-1] for l in out.splitlines() if l.strip() and not l.split("\t")[-1].startswith("regression_tests/")]
        if bad:
            print("PATHS OUTSIDE regression_tests:", bad, "REWARD=0")
            return
        rc, out = sh(f"git apply {patch}", cwd=base)
        if rc != 0:
            print("PATCH FAILED", out[:500], "REWARD=0")
            return
        pkg_rel = imp.replace(".", "/")
        prefix = runner_prefix(sys.executable)
        verdict, detail = {}, {}
        base_counts = None
        for state in ["pristine"] + decoys + mutants:
            d = os.path.join(tmp, "variant_" + state)
            shutil.copytree(base, d, ignore=shutil.ignore_patterns("regression_tests"))
            if state != "pristine":
                rc, out = sh(f"git apply {os.path.join(task_dir, 'tests', state + '.patch')}", cwd=d)
                if rc != 0:
                    verdict[state] = "variant-failed"
                    continue
            pkg = os.path.join(d, pkg_rel)
            if not os.path.exists(pkg) and os.path.exists(pkg + ".py"):
                pkg += ".py"
            for cand in (pkg, os.path.join(d, "src", pkg_rel), os.path.join(d, "src", pkg_rel) + ".py"):
                if os.path.exists(cand):
                    pkg = cand
                    break
            rc, counts = run_cell(os.path.join(tmp, "cells", state, "work"), pkg, imp,
                                  os.path.join(base, "regression_tests"), prefix)
            detail[state] = (rc, counts[:3] if counts else None)
            if state == "pristine":
                base_counts = counts
                ok = rc in (0, 1) and counts is not None and counts[0] >= 1 and counts[1] + counts[2] == 0
                verdict[state] = "ok" if ok else "wrong"
                continue
            if rc not in (0, 1) or counts is None or base_counts is None or counts[0] != base_counts[0] \
                    or counts[3] != base_counts[3]:
                verdict[state] = "invalid"
            elif state in decoys:
                verdict[state] = "ok" if counts[1] + counts[2] == 0 else "wrong"
            else:
                verdict[state] = "ok" if counts[1] + counts[2] >= 1 else "wrong"
        caught = [m for m in mutants if verdict.get(m) == "ok"]
        reward = int(verdict.get("pristine") == "ok" and all(verdict.get(x) == "ok" for x in decoys)
                     and len(caught) == len(mutants))
        odd = {s: (verdict.get(s), detail.get(s)) for s in decoys + mutants if verdict.get(s) not in ("ok", "wrong")}
        print(f"original_passes={verdict.get('pristine') == 'ok'} decoys_pass={[verdict.get(x) == 'ok' for x in decoys]} "
              f"mutants_caught={len(caught)}/{len(mutants)} missed={[m for m in mutants if m not in caught]} "
              f"REWARD={reward}" + (f" not_counted={odd}" if odd else "") + ("" if prefix else " (cells not run as nobody)"))
        print("cells:", {s: detail.get(s) for s in ["pristine"] + decoys + mutants})
    finally:
        as_root(["rm", "-rf", tmp])
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main(*sys.argv[1:4])
