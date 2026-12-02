"""Offline check that recording survives probes that hang, swallow interrupts or kill the process.

usage: python local/test_recorder.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import agent  # noqa: E402

agent.RECORD_CHUNK_SECONDS = 6


class T:
    src_root = os.path.join(HERE, "fixtures")


probes = ["ok(1)", "retry_forever()", "ok(2)", "swallow_everything()", "ok(3)", "die()", "ok(4)", "1/0"]
got = agent._record_once(T(), "from fakelib import ok, retry_forever, swallow_everything, die\n", probes, "t")
kinds = [(r["expr"], r["kind"], r.get("value"), r.get("exc")) for r in got["records"]]
want = [("ok(1)", "ok", 2, None), ("retry_forever()", "skip", None, None), ("ok(2)", "ok", 4, None),
        ("swallow_everything()", "skip", None, None), ("ok(3)", "ok", 6, None), ("die()", "skip", None, None),
        ("ok(4)", "ok", 8, None), ("1/0", "raises", None, "ZeroDivisionError")]
print("all passed" if kinds == want else f"FAILED: {kinds}")
sys.exit(0 if kinds == want else 1)
