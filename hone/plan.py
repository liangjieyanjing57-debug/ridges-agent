#!/usr/bin/env python3
"""Turn hone/RUN into the test matrix, with list prices from OpenRouter.

hone/RUN holds one test per line; '#' starts a comment:

    <openrouter model id>  <low|medium|high|max>  <cap USD per task>  [timeout s, default 540]

Every line is run on both sample tasks, so the most this run can spend is
twice the sum of the caps. Anything wrong (an unknown model, a model without
tool calling, a missing price, a cap over MAX_CAP) stops the plan, and then
nothing runs and nothing is spent.

Writes matrix=<json> and total_cap=<usd> to $GITHUB_OUTPUT and a table to
$GITHUB_STEP_SUMMARY. MODELS_JSON (a file) replaces the live model list in tests.
"""
import json
import os
import sys
import urllib.request
from pathlib import Path

FIXTURES = ["v3-yamlcpp-e6225d04", "v3-terminal-urlooker-651460ec"]
EFFORTS = {"low", "medium", "high", "max"}
MAX_CAP = 3.0          # per task; a safety rail against a typo such as 15 for 1.5
MAX_TOTAL = 10.0       # per run
MODELS_URL = "https://openrouter.ai/api/v1/models"


def fail(message):
    print(f"plan stopped: {message}", file=sys.stderr)
    emit([], 0.0)
    sys.exit(1)


def emit(matrix, total):
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a") as handle:
            handle.write(f"matrix={json.dumps(matrix, separators=(',', ':'))}\n")
            handle.write(f"total_cap={total:.2f}\n")


def read_run(path):
    tests = []
    for number, raw in enumerate(Path(path).read_text().splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) not in (3, 4):
            fail(f"line {number}: expected '<model> <effort> <cap> [timeout]'")
        model, effort, cap = parts[0], parts[1], parts[2]
        if effort not in EFFORTS:
            fail(f"line {number}: effort must be one of {sorted(EFFORTS)}")
        try:
            cap = float(cap)
            timeout = int(parts[3]) if len(parts) == 4 else 540
        except ValueError:
            fail(f"line {number}: cap and timeout must be numbers")
        if not 0 < cap <= MAX_CAP:
            fail(f"line {number}: cap must be above 0 and at most {MAX_CAP}")
        if not 60 <= timeout <= 3600:
            fail(f"line {number}: timeout must be 60 to 3600 seconds")
        tests.append({"model": model, "effort": effort, "cap": cap, "timeout": timeout})
    return tests


def load_models():
    source = os.environ.get("MODELS_JSON")
    if source:
        return json.loads(Path(source).read_text())["data"]
    request = urllib.request.Request(MODELS_URL, headers={"User-Agent": "hone-test"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)["data"]


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "hone/RUN"
    if not Path(path).exists():
        print("no hone/RUN: nothing to run")
        emit([], 0.0)
        return 0
    tests = read_run(path)
    if not tests:
        print("hone/RUN has no tests: nothing to run")
        emit([], 0.0)
        return 0
    models = {m.get("id"): m for m in load_models()}
    matrix, rows = [], []
    for index, test in enumerate(tests, 1):
        model = models.get(test["model"].split(":", 1)[0])
        if model is None:
            fail(f"OpenRouter has no model {test['model']}")
        params = set(model.get("supported_parameters") or [])
        if "tools" not in params:
            fail(f"{test['model']} does not take tool calls, which the miner needs")
        pricing = model.get("pricing") or {}
        try:
            price_in = float(pricing["prompt"]) * 1e6
            price_out = float(pricing["completion"]) * 1e6
        except (KeyError, TypeError, ValueError):
            fail(f"{test['model']} has no token prices")
        if price_in <= 0 or price_out <= 0:
            fail(f"{test['model']} lists a zero price; the cap needs a real one")
        safe = f'{index:02d}_' + test["model"].replace("/", "_").replace(":", "_") + "_" + test["effort"]
        for fixture in FIXTURES:
            matrix.append({**test, "fixture": fixture, "price_in": round(price_in, 4),
                           "price_out": round(price_out, 4), "key": f"{safe}__{fixture}"})
        rows.append(f"| {test['model']} | {test['effort']} | ${test['cap']:.2f} | {test['timeout']} s "
                    f"| ${price_in:.3f} / ${price_out:.3f} |")
    total = sum(item["cap"] for item in matrix)
    if total > MAX_TOTAL:
        fail(f"the caps add up to ${total:.2f}, over the ${MAX_TOTAL:.2f} limit for one run")
    summary = ["## Hone offline test plan", "",
               "| model | effort | cap per task | timeout | list price per M tokens (in / out) |",
               "|---|---|---|---|---|", *rows, "",
               f"{len(matrix)} tasks; the most this run can spend is ${total:.2f}."]
    print("\n".join(summary))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as handle:
            handle.write("\n".join(summary) + "\n")
    emit(matrix, total)
    return 0


if __name__ == "__main__":
    sys.exit(main())
