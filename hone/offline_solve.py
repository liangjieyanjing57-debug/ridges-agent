#!/usr/bin/env python3
"""Solve one of Hone's retired sample tasks offline, then grade it like a validator.

  offline_solve.py solve   run the demo miner's own model loop on the fixture (paid)
  offline_solve.py grade   grade the saved answer in the pinned Docker sandbox (free)

The solve step uses the live miner's code path: the same prompts, read-only
workspace tools and submission checks, and the same deadline rule (the smaller
of the lease and BEDROCK_REQUEST_TIMEOUT_S, less the upload reserve). There is
no chain, wallet or validator: the workspace comes from the fixture.

Spending is capped per task. Before every model call the meter adds the worst
case of that call (a full BEDROCK_MAX_TOKENS answer) to what is already spent,
and stops the task instead of calling when that could pass MAX_USD. A call that
fails without a response is counted at its worst case. When the endpoint is
OpenRouter the request also asks for the exact cost of each call.

Run grading in a separate step without the API key in its environment.

Environment:
  HONE_DIR            checkout of hone-subnet-org/hone-subnet (default: hone)
  FIXTURE             fixture directory name under tests/fixtures
  OUT                 output directory (default: out)
  BEDROCK_API_KEY, BEDROCK_BASE_URL, BEDROCK_MODEL, BEDROCK_REASONING_EFFORT,
  BEDROCK_REQUEST_TIMEOUT_S, BEDROCK_MAX_TOKENS   as for the demo miner
  LEASE_S             seconds a validator lease leaves to answer (default 600)
  MAX_USD             spending cap for this task in USD (required for solve, > 0)
  PRICE_IN_PER_M, PRICE_OUT_PER_M  USD per million tokens, used for the worst
                      case and when the provider does not report the cost
  STRIP_LOGPROBS=1    leave log probabilities out of the request (validators do
                      not require them)
"""
import asyncio
import contextlib
import io
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

HONE = Path(os.environ.get("HONE_DIR", "hone")).resolve()
sys.path.insert(0, str(HONE))
sys.path.insert(0, str(HONE / "scripts"))

READ_ALLOWANCE_TOKENS = 12_000  # one more 32 KiB file read, roughly, on top of the last turn


class BudgetStop(Exception):
    """Raised instead of a model call that could take the task over its cap."""


class Meter:
    """Counts every HTTP response from the model endpoint and enforces the cap."""

    def __init__(self, cap, price_in, price_out, max_tokens):
        self.cap = cap
        self.price_in = price_in
        self.price_out = price_out
        self.max_tokens = max_tokens
        self.calls = []
        self.spent = 0.0          # known cost of answered calls
        self.unknown_upper = 0.0  # worst case of calls that got no response
        self.last_prompt = 0
        self.last_completion = 0
        self.stopped = None
        self.list_price_of_reported = 0.0  # what the reported calls would cost at the list price
        self.reported = 0.0

    def worst_next(self):
        prompt = self.last_prompt + self.last_completion + READ_ALLOWANCE_TOKENS
        worst = prompt / 1e6 * self.price_in + self.max_tokens / 1e6 * self.price_out
        # If the provider that served us charges more than the list price, scale up.
        if self.list_price_of_reported > 0:
            worst *= max(1.0, self.reported / self.list_price_of_reported)
        return worst

    def check(self):
        bound = self.spent + self.unknown_upper + self.worst_next()
        if bound > self.cap:
            self.stopped = (f"stopped before call {len(self.calls) + 1}: spent ${self.spent:.4f}"
                            f" + unknown ${self.unknown_upper:.4f} + worst next ${self.worst_next():.4f}"
                            f" > cap ${self.cap:.2f}")
            raise BudgetStop(self.stopped)

    def record(self, status_code, body, seconds):
        entry = {"http": status_code, "seconds": round(seconds, 1)}
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            entry["error"] = body[:200].decode("utf-8", "replace")
            self.calls.append(entry)
            return
        usage = data.get("usage") or {}
        prompt = int(usage.get("prompt_tokens") or 0)
        completion = int(usage.get("completion_tokens") or 0)
        details = usage.get("completion_tokens_details") or {}
        reported = usage.get("cost")
        if isinstance(reported, (int, float)) and not isinstance(reported, bool):
            cost, source = float(reported), "reported"
            self.reported += cost
            self.list_price_of_reported += prompt / 1e6 * self.price_in + completion / 1e6 * self.price_out
        else:
            cost, source = prompt / 1e6 * self.price_in + completion / 1e6 * self.price_out, "estimated"
        choices = data.get("choices") or [{}]
        choice = choices[0] if isinstance(choices[0], dict) else {}
        logprobs = choice.get("logprobs")
        records = logprobs.get("content") if isinstance(logprobs, dict) else None
        alternatives = None
        if isinstance(records, list) and records and isinstance(records[0], dict):
            alternatives = len(records[0].get("top_logprobs") or [])
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        entry.update({
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "reasoning_tokens": int(details.get("reasoning_tokens") or 0),
            "cost_usd": round(cost, 6),
            "cost_source": source,
            "provider": data.get("provider"),
            "model": data.get("model"),
            "finish_reason": choice.get("finish_reason"),
            "tool_calls": len(message.get("tool_calls") or []),
            "logprob_alternatives": alternatives,
        })
        if data.get("error"):
            entry["error"] = json.dumps(data["error"], ensure_ascii=False)[:300]
        self.spent += cost
        if prompt or completion:
            self.last_prompt, self.last_completion = prompt, completion
        self.calls.append(entry)

    def record_failure(self, exc, seconds):
        worst = self.worst_next()
        self.unknown_upper += worst
        self.calls.append({"http": None, "seconds": round(seconds, 1),
                           "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                           "unknown_cost_upper_usd": round(worst, 6)})

    def totals(self):
        answered = [c for c in self.calls if "prompt_tokens" in c]
        sources = {c["cost_source"] for c in answered}
        providers = sorted({str(c["provider"]) for c in answered if c.get("provider")})
        return {
            "model_calls": len(self.calls),
            "prompt_tokens": sum(c["prompt_tokens"] for c in answered),
            "completion_tokens": sum(c["completion_tokens"] for c in answered),
            "reasoning_tokens": sum(c["reasoning_tokens"] for c in answered),
            "cost_usd": round(self.spent, 4),
            "cost_source": "reported" if sources == {"reported"} else ("estimated" if sources else None),
            "unknown_cost_upper_usd": round(self.unknown_upper, 4),
            "providers": providers,
            "cap_usd": self.cap,
            "budget_stop": self.stopped,
        }


def meter_http(client, meter, openrouter, strip_logprobs):
    """Route the demo client's HTTP calls through the meter."""
    original = client._http.post

    async def post(url, *args, **kwargs):
        meter.check()
        content = kwargs.get("content")
        if content is not None and (openrouter or strip_logprobs):
            body = json.loads(content)
            if openrouter:
                body["usage"] = {"include": True}  # OpenRouter then reports the exact cost
            if strip_logprobs:
                # Validators do not require log probabilities; a provider that returns
                # fewer than five alternatives for one token fails the demo client.
                body.pop("logprobs", None)
                body.pop("top_logprobs", None)
            kwargs["content"] = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        started = time.monotonic()
        try:
            response = await original(url, *args, **kwargs)
        except BaseException as exc:
            meter.record_failure(exc, time.monotonic() - started)
            raise
        meter.record(response.status_code, response.content, time.monotonic() - started)
        return response

    client._http.post = post


def paths():
    out = Path(os.environ.get("OUT", "out"))
    out.mkdir(parents=True, exist_ok=True)
    name = os.environ["FIXTURE"]
    return out, name, HONE / "tests" / "fixtures" / name, out / f"{name}.result.json"


async def run_solve(fixture, meter, openrouter, strip_logprobs, lease_s, info):
    from rlvr.neurons.demo_miner import BedrockClient, DemoMiner, DemoMinerSettings
    from rlvr.v3.miner_workspace import WorkspaceReader
    import try_task

    identity, refs = try_task.load(fixture)
    settings = DemoMinerSettings()
    meter.max_tokens = settings.bedrock_max_tokens
    client = BedrockClient(settings)
    meter_http(client, meter, openrouter, strip_logprobs)
    miner = DemoMiner(settings, client)
    request = SimpleNamespace(identity=identity, workspace=SimpleNamespace(sha256=refs["workspace"].sha256))
    # The live miner: timeout = min(lease left, BEDROCK_REQUEST_TIMEOUT_S); the model
    # deadline keeps the upload reserve; workspace preparation shares the deadline.
    timeout_s = min(lease_s, settings.bedrock_request_timeout_s)
    deadline = time.monotonic() + timeout_s - settings.bedrock_upload_reserve_s
    info.update({"deadline_s": round(timeout_s - settings.bedrock_upload_reserve_s, 1),
                 "max_tokens": settings.bedrock_max_tokens,
                 "max_tool_calls": settings.miner_max_workspace_tool_calls,
                 "terminal": try_task.is_terminal(identity)})
    events = []
    try:
        with tempfile.TemporaryDirectory(prefix="hone-offline-") as temporary:
            root = Path(temporary)
            scratch = root / "scratch"
            scratch.mkdir()
            workspace = try_task.unpack(fixture, "workspace", root / "workspace", scratch)
            reader = WorkspaceReader(workspace)
            _completion, events, submission = await miner._generate(request, reader, deadline)
    finally:
        await client.aclose()
    info["workspace_tool_calls"] = sum(1 for e in events if e.get("event_type") == "tool_call")
    return submission


def solve():
    out, name, fixture, result_path = paths()
    cap = float(os.environ.get("MAX_USD") or 0)
    if not cap > 0:
        print("MAX_USD must be set above 0; nothing was spent", file=sys.stderr)
        return 2
    price_in = float(os.environ.get("PRICE_IN_PER_M") or 0)
    price_out = float(os.environ.get("PRICE_OUT_PER_M") or 0)
    if not (price_in > 0 and price_out > 0):
        print("PRICE_IN_PER_M and PRICE_OUT_PER_M are needed for the cap; nothing was spent", file=sys.stderr)
        return 2
    lease_s = float(os.environ.get("LEASE_S") or 600)
    openrouter = ("openrouter.ai" in os.environ.get("BEDROCK_BASE_URL", "")
                  or os.environ.get("USAGE_INCLUDE") == "1")
    strip_logprobs = os.environ.get("STRIP_LOGPROBS") == "1"
    meter = Meter(cap, price_in, price_out, int(os.environ.get("BEDROCK_MAX_TOKENS") or 16_384))
    result = {"fixture": name, "model": os.environ.get("BEDROCK_MODEL"),
              "reasoning_effort": os.environ.get("BEDROCK_REASONING_EFFORT", "high"),
              "request_timeout_s": os.environ.get("BEDROCK_REQUEST_TIMEOUT_S", "280 (default)"),
              "lease_s": lease_s, "price_in_per_m": price_in, "price_out_per_m": price_out,
              "logprobs_requested": not strip_logprobs}
    started = time.monotonic()
    info = {}
    try:
        submission = asyncio.run(run_solve(fixture, meter, openrouter, strip_logprobs, lease_s, info))
        answer = out / f"{name}.{'sh' if info['terminal'] else 'diff'}"
        answer.write_bytes(submission)
        result.update({"status": "answered", "answer_file": answer.name, "answer_bytes": len(submission)})
    except BudgetStop as exc:
        result.update({"status": "budget_stop", "error": str(exc)})
    except Exception as exc:  # keep the record instead of losing the run
        kind = "timeout" if isinstance(exc, (TimeoutError, asyncio.TimeoutError)) else "error"
        result.update({"status": kind, "error": f"{type(exc).__name__}: {str(exc)[:300]}"})
        (out / f"{name}.error.txt").write_text(traceback.format_exc())
    result["solve_seconds"] = round(time.monotonic() - started, 1)
    result.update(info)
    result.update(meter.totals())
    (out / f"{name}.calls.json").write_text(json.dumps(meter.calls, ensure_ascii=False, indent=1))
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=1))
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


def grade():
    import try_task

    out, name, fixture, result_path = paths()
    result = json.loads(result_path.read_text()) if result_path.exists() else {"fixture": name, "status": "missing"}
    if result.get("status") != "answered":
        print(f"no answer to grade (status {result.get('status')})")
        return 0
    buffer = io.StringIO()
    started = time.monotonic()
    try:
        with contextlib.redirect_stdout(buffer):
            code = try_task.grade(fixture, out / result["answer_file"])
    except Exception as exc:
        code = None
        result["grade_error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        (out / f"{name}.grade_error.txt").write_text(traceback.format_exc())
    verdict = buffer.getvalue()
    (out / f"{name}.grade.txt").write_text(verdict)
    lines = verdict.splitlines()
    status = next((line.split(":", 1)[1].strip() for line in lines if line.startswith("status:")), None)
    checks = [line.strip() for line in lines if line.startswith("  ") and ": " in line and "failed check" not in line]
    result.update({
        "grade_exit": code,
        "grade_seconds": round(time.monotonic() - started, 1),
        "grade_status": status or "ungraded",
        "checks": checks[:12],
        "checks_passed": sum(1 for c in checks if c.endswith(": passed")),
        "checks_total": len(checks),
        "passed": status == "passed",
    })
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=1))
    print(verdict)
    return 0


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "solve":
        sys.exit(solve())
    if command == "grade":
        sys.exit(grade())
    print(__doc__)
    sys.exit(2)
