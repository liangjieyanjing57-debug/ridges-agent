"""A/B comparison on the public samples with a real model (not part of the agent).

A = one model call that writes the suite (no checks).
B = the full agent (stability checks, rewrite checks, mutation-guided additions).
Both use the same model and the same per-problem budget. Every run is graded with verify.py.
Stops before the total spend passes --cap.

usage: python ab_run.py --bench <ridges-bench>/test-generation --work <workdir>
                        --problems a,b,c --repeats 3 --cap 4.0 --out results.jsonl
Needs OPENROUTER_API_KEY in the environment.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import agent  # noqa: E402


def grade(task_dir, app, patch_path):
    p = subprocess.run([sys.executable, os.path.join(HERE, "verify.py"), task_dir, app, patch_path],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=1800)
    lines = p.stdout.strip().splitlines()
    summary = next((l for l in lines if "REWARD=" in l), lines[-1] if lines else "")
    cells = next((l for l in lines if l.startswith("cells:")), "")
    return ("REWARD=1" in summary), (summary + " " + cells).strip()


def fresh_suite_dir(app):
    shutil.rmtree(os.path.join(app, "regression_tests"), ignore_errors=True)
    os.makedirs(os.path.join(app, "regression_tests"))


def run_a(statement):
    task = agent.Task(statement)
    model = agent.Model()
    suite = agent.Suite(task)
    suite.files = agent.parse_files(model.chat(agent.first_prompt(task, agent.build_context(task)), max_tokens=16000))
    if not suite.files:
        suite.files = agent.fallback_suite(task)
    return agent.make_patch(task, suite), model.spent


def run_b(statement):
    spent = {}
    orig = agent.Model

    class Tracked(orig):
        def __init__(self):
            super().__init__()
            spent["m"] = self

    agent.Model = Tracked
    try:
        patch = agent.solve(statement)
    finally:
        agent.Model = orig
    return patch, spent["m"].spent if "m" in spent else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bench", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--problems", required=True)
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--cap", type=float, default=4.0)
    ap.add_argument("--out", default="results.jsonl")
    ap.add_argument("--arms", default="A,B", help="which arms to run: A, B or A,B")
    args = ap.parse_args()
    arms = [a.strip().upper() for a in args.arms.split(",") if a.strip().upper() in ("A", "B")] or ["A", "B"]
    os.environ.setdefault("RIDGES_MAX_COST_USD", "0.29")
    # A run can spend its whole budget plus the last call it started; never start one that could pass the cap.
    margin = float(os.environ["RIDGES_MAX_COST_USD"]) + 0.06
    total = 0.0
    rows = []
    with open(args.out, "a") as out:
        for rep in range(args.repeats):
            for prob in [p for p in args.problems.split(",") if p]:
                for arm in arms:
                    if total > args.cap - margin:
                        print(f"stopping: spent {total:.3f} of cap {args.cap}")
                        return summarize(rows)
                    task_dir = os.path.join(args.bench, prob)
                    app = os.path.join(args.work, prob, "app")
                    statement = open(os.path.join(task_dir, "instruction.md")).read().replace("/app", app)
                    fresh_suite_dir(app)
                    # The agent's time limit comes from the task, as in the sandbox ([agent] timeout_sec).
                    toml = open(os.path.join(task_dir, "task.toml")).read()
                    m = re.search(r"\[agent\][^\[]*?timeout_sec\s*=\s*([\d.]+)", toml, re.S)
                    agent.AGENT_TIMEOUT = float(m.group(1)) if m else 1500.0
                    os.environ["AGENT_TIMEOUT"] = str(agent.AGENT_TIMEOUT)
                    agent.START = time.time()
                    # Same margin as the agent keeps in production (it is killed at AGENT_TIMEOUT).
                    agent.DEADLINE = agent.START + max(120.0, agent.AGENT_TIMEOUT * 0.85 - 30.0)
                    agent._REPO_TEST_BASELINE.clear()
                    t0 = time.time()
                    try:
                        patch, cost = (run_a if arm == "A" else run_b)(statement)
                        err = None
                    except Exception as e:  # keep going with the next run
                        patch, cost, err = "", 0.0, repr(e)
                    total += cost
                    pp = os.path.join(args.work, f"{prob}.{arm}.{rep}.diff")
                    open(pp, "w").write(patch)
                    ok, detail = grade(task_dir, app, pp) if patch else (False, "no patch")
                    row = dict(problem=prob, arm=arm, rep=rep, reward=int(ok), cost=round(cost, 4),
                               seconds=round(time.time() - t0), detail=detail, error=err, total=round(total, 4))
                    rows.append(row)
                    out.write(json.dumps(row) + "\n")
                    out.flush()
                    print(json.dumps(row), flush=True)
    summarize(rows)


def summarize(rows):
    print("\n=== summary (reward per repeat; 'all' = solved in every repeat) ===")
    probs = sorted({r["problem"] for r in rows})
    for arm in ("A", "B"):
        all_ok = 0
        mean = []
        cost = []
        for p in probs:
            rs = [r for r in rows if r["problem"] == p and r["arm"] == arm]
            if not rs:
                continue
            mean += [r["reward"] for r in rs]
            cost += [r["cost"] for r in rs]
            all_ok += int(all(r["reward"] for r in rs))
            print(f"{arm} {p}: {[r['reward'] for r in rs]} cost/run=${sum(r['cost'] for r in rs) / len(rs):.3f}")
        if mean:
            print(f"{arm}: mean={sum(mean) / len(mean):.2f} all_repeats={all_ok}/{len(probs)} "
                  f"avg_cost=${sum(cost) / len(cost):.3f}")


if __name__ == "__main__":
    main()
