"""Offline harness: runs the agent pipeline with a scripted model instead of a real one.

The scripted model returns (1) the sample's reference suite plus deliberately bad tests, so that the
keep/drop machinery can be checked without paying for inference. Not part of the agent.

usage: python harness.py <task_dir> <app_dir> <out_patch>
"""
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import agent  # noqa: E402

BAD_TESTS = '''import tenacity
from tenacity import stop_after_attempt, wait_fixed, Retrying


def test_wrong_expectation():
    r = Retrying(stop=stop_after_attempt(3), sleep=lambda s: None, reraise=True)
    calls = []
    def f():
        calls.append(1)
        raise ValueError
    try:
        r(f)
    except ValueError:
        pass
    assert len(calls) == 4  # wrong on purpose: the code makes 3 attempts


def test_flaky():
    import random
    assert random.random() < 0.5


def test_depends_on_file():
    assert __file__.endswith(".py")


def test_internal_name():
    assert tenacity._utils is not None


def test_correct_one():
    assert wait_fixed(2)(None) == 2
'''


def reference_suite(task_dir):
    s = open(os.path.join(task_dir, "solution/solve.sh")).read()
    m = re.search(r"cat > regression_tests/(\S+) <<'PY'\n(.*?)\nPY\n", s, re.S)
    return m.group(1), m.group(2) + "\n"


class ScriptedModel(agent.Model):
    def __init__(self, task_dir):
        super().__init__()
        self.task_dir = task_dir
        self.calls = []

    def remaining(self):
        return 1.0

    def chat(self, messages, max_tokens=14000, min_budget=0.02):
        user = messages[-1]["content"]
        kind = "first" if "Write the regression suite now" in user else (
            "repair" if "gave these failures" in user else "improve")
        self.calls.append(kind)
        if kind == "first":
            name, body = reference_suite(self.task_dir)
            return f"### FILE: {name}\n```python\n{body}```\n### FILE: test_extra.py\n```python\n{BAD_TESTS}```\n"
        if kind == "improve":
            m = re.findall(r"Change \d+:", user)
            print(f"[harness] improve prompt with {len(m)} undetected changes")
            return None
        return None


def main(task_dir, app_dir, out):
    statement = open(os.path.join(task_dir, "instruction.md")).read().replace("/app", app_dir)
    shutil.rmtree(os.path.join(app_dir, "regression_tests"), ignore_errors=True)
    os.makedirs(os.path.join(app_dir, "regression_tests"))
    scripted = ScriptedModel(task_dir)
    agent.Model = lambda: scripted
    patch = agent.solve(statement)
    open(out, "w").write(patch)
    print("[harness] model calls:", scripted.calls)
    print("[harness] patch bytes:", len(patch))


if __name__ == "__main__":
    main(*sys.argv[1:4])
