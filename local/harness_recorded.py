"""Offline harness for the recorded-behaviour pipeline (not part of the agent).

A scripted model stands in for the real one: it returns no first suite, a fixed probe file for the
probe request, and fixed extra probes for the first request about undetected changes. This checks the
plumbing (recording, test emission, filtering, survivor rounds, patch) without paying for inference.

usage: python harness_recorded.py <task_dir> <app_dir> <probe_file> <extra_probe_file> <out_patch>
"""
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import agent  # noqa: E402


class ScriptedModel(agent.Model):
    def __init__(self, probe_text, extra_text):
        super().__init__()
        self.probe_text = probe_text
        self.extra_text = extra_text
        self.setup, self.probes = agent.split_probe_text(probe_text)
        self.calls = []

    def remaining(self):
        return 1.0

    AREAS = 4

    def chat2(self, messages, max_tokens=14000, min_budget=0.02):
        return self.chat(messages, max_tokens, min_budget), "stop"

    def chat(self, messages, max_tokens=14000, min_budget=0.02):
        user = messages[-1]["content"]
        if "split the behaviour in scope into" in user:
            kind = "areas"
            out = "\n".join(f"AREA: part {i + 1} | names | behaviours" for i in range(self.AREAS))
        elif "Write the probes for this area only" in user:
            kind = "area_probes"
            i = int(user.split("Write the probes for this area only:\n")[1].split("part ")[1].split(" ")[0]) - 1
            chunk = self.probes[i::self.AREAS]
            # Reply in the messy shapes seen from the real model: blocks closed early, text between blocks.
            half = len(chunk) // 2
            out = ("```probes\n" + "\n".join(chunk[:half]) + "\n```\nMore probes:\n```python\n"
                   + "\n".join(chunk[half:]) + "\n```")
        elif "Write the regression suite now" in user:
            kind, out = "first", ""
        elif "This is step 1 of 2" in user:
            kind, out = "setup", f"```python\n{self.setup}\n```"
        elif "This is step 2 of 2" in user:
            kind, out = "probes", "```probes\n" + "\n".join(self.probes) + "\n```"
        elif "These are far too few" in user:
            kind, out = "top_up", ""
        elif "so the probes do not yet observe that behaviour" in user:
            kind = "more_probes"
            n = user.count("\nChange ")
            print(f"[harness] more-probes request with {n} undetected changes", flush=True)
            for block in user.split("```diff\n")[1:]:
                changed = [l for l in block.split("```")[0].splitlines() if l[:1] in "+-" and l[:3] not in ("+++", "---")]
                print("[harness]   ", " | ".join(changed)[:200], flush=True)
            out = self.extra_text if "more_probes" not in self.calls else ""
        else:
            kind, out = "other", ""
        self.calls.append(kind)
        return out


def main(task_dir, app, probe_file, extra_file, out_patch):
    suite_dir = os.path.join(app, "regression_tests")
    shutil.rmtree(suite_dir, ignore_errors=True)
    os.makedirs(suite_dir)
    statement = open(os.path.join(task_dir, "instruction.md")).read().replace("/app", app)
    model = ScriptedModel(open(probe_file).read(), open(extra_file).read())
    agent.Model = lambda: model
    t0 = time.time()
    patch = agent.solve(statement)
    print(f"[harness] solve took {time.time() - t0:.0f}s, model calls: {model.calls}", flush=True)
    with open(out_patch, "w") as fh:
        fh.write(patch)
    shutil.rmtree(suite_dir, ignore_errors=True)
    os.makedirs(suite_dir)


if __name__ == "__main__":
    main(*sys.argv[1:6])
