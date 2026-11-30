"""Local emulation of the sample verifier (for offline checks only, not part of the agent).

usage: python verify.py <task_dir> <app_dir> <patch_file>
Runs the suite from the patch against the original library, every decoy and every mutant.
"""
import os
import shutil
import subprocess
import sys
import tempfile


def sh(cmd, cwd=None, env=None, timeout=120):
    p = subprocess.run(cmd, cwd=cwd, env=env, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    return p.returncode, p.stdout.decode("utf-8", "replace")


def main(task_dir, app_dir, patch):
    envs = dict(l.strip().split("=", 1) for l in open(os.path.join(task_dir, "tests/sample.env")) if "=" in l)
    imp = envs["IMPORT_NAME"]
    mutants = envs["MUTANTS"].strip('"').split()
    decoys = envs["DECOYS"].strip('"').split()
    work = tempfile.mkdtemp(prefix="verify_")
    base = os.path.join(work, "base")
    shutil.copytree(app_dir, base, ignore=shutil.ignore_patterns("regression_tests", "__pycache__"))
    os.makedirs(os.path.join(base, "regression_tests"), exist_ok=True)
    rc, out = sh(f"git apply {patch}", cwd=base)
    if rc != 0:
        print("PATCH FAILED", out)
        return
    results = {}
    for state in ["original"] + decoys + mutants:
        d = os.path.join(work, state)
        shutil.copytree(base, d)
        if state != "original":
            rc, out = sh(f"git apply {os.path.join(task_dir, 'tests', state + '.patch')}", cwd=d)
            if rc != 0:
                print(state, "patch apply failed", out[:200])
                continue
        run = os.path.join(work, "run_" + state)
        os.makedirs(os.path.join(run, "tmp"))
        shutil.copytree(os.path.join(d, imp), os.path.join(run, "src", imp))
        shutil.copytree(os.path.join(base, "regression_tests"), os.path.join(run, "regression_tests"))
        env = {"PATH": os.environ["PATH"], "HOME": os.path.join(run, "tmp"), "TMPDIR": os.path.join(run, "tmp"),
               "PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": os.path.join(run, "src")}
        rc, out = sh(f"{sys.executable} -m pytest {run}/regression_tests -q -p no:cacheprovider -c /dev/null --rootdir={run}",
                     cwd=run, env=env, timeout=120)
        results[state] = rc
    ok_orig = results.get("original") == 0
    ok_decoys = all(results.get(d) == 0 for d in decoys)
    caught = [m for m in mutants if results.get(m, 0) != 0]
    reward = int(ok_orig and ok_decoys and len(caught) == len(mutants))
    print(f"original_passes={ok_orig} decoys_pass={[results.get(d) == 0 for d in decoys]} "
          f"mutants_caught={len(caught)}/{len(mutants)} missed={[m for m in mutants if m not in caught]} REWARD={reward}")
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main(*sys.argv[1:4])
