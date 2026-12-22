"""SN50 push miner for the current SN50 rules (synth.arbos.life llm.txt v2.21, BX rule).

SN50 no longer queries miner axons. Every registered hotkey signs its forecasts (Epistula v2, sr25519 by the
hotkey) and POSTs them to the validator endpoint. Only credit-stride rounds earn BX credit, so we send exactly those:
  - 1h  (BTC ETH SOL XRP HYPE): rounds starting at :00 :15 :30 :45, window [T-120 s, T)
  - 24h (13 assets, index i): one round per hour per asset, at minute (i mod 5) of the hour, window [T-240 s, T)
Forecasts come from our model (synth/miner/live_sim.py + modeling.py). Run from ~/synth-subnet with PYTHONPATH=.

  python push_miner.py --hotkey synth              # service loop
  python push_miner.py --hotkey synth --selftest   # health check, build + validate, one real send of one 1h BTC round
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import sys
import time
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

import requests

EP = os.environ.get("SN50_ENDPOINT", "https://synth.arbos.life")
VALIDATOR = "5Gy7xTzDwXYw4JV1TUUUt28PwUTQ95HBCYFJMwkaDmnbQUJ5"
A1H = ["BTC", "ETH", "SOL", "XRP", "HYPE"]
A24 = ["BTC", "ETH", "SOL", "XRP", "HYPE", "XAU", "SP500", "NVDAX", "GOOGLX", "TSLAX", "AAPLX", "WTIOIL", "SPCX"]
COMP = {"1h": dict(ti=60, tl=3600, window=120),
        "24h": dict(ti=300, tl=86400, window=240)}
# Seconds before the start at which a forecast is built. The last minute bar closes 60 s before the start; for the coins the
# second bars are used up to 45 s before it. A round has at most 8 forecasts of about 1 to 2 s each.
LEAD = {a: (43 if a in A1H else 57) for a in A24}
LOG_DIR = Path(os.environ.get("SN50_PUSH_LOG", Path.home() / "synth_push"))
LOG_DIR.mkdir(parents=True, exist_ok=True)
SESSION = requests.Session()
OFFSET = 0.0  # server clock minus local clock, seconds


def log(*a):
    print(datetime.now(timezone.utc).strftime("%H:%M:%S"), *a, flush=True)


def now() -> float:
    return time.time() + OFFSET


def sync_clock():
    global OFFSET
    t0 = time.time()
    r = SESSION.get(f"{EP}/v1/health", timeout=10)
    t1 = time.time()
    r.raise_for_status()
    h = r.json()
    OFFSET = h["server_time_ms"] / 1000 - (t0 + t1) / 2
    return h


def jobs_for(T: int):
    """Credit-stride jobs whose round starts at unix second T (a whole minute)."""
    out = []
    if T % 900 == 0:
        out += [("1h", a) for a in A1H]
    if T % 3600 < 300:
        m = T // 60
        out += [("24h", a) for i, a in enumerate(A24) if m % 5 == i % 5]
    return out


def iso(T: int) -> str:
    return datetime.fromtimestamp(T, tz=timezone.utc).isoformat()


def build(comp: str, asset: str, T: int):
    """Our forecast for (comp, asset, T): returns (simulation_input dict, simulation_output JSON string)."""
    from synth.miner.live_sim import generate_simulations
    from synth.simulation_input import SimulationInput
    from synth.validator.response_validation_v2 import validate_responses

    c = COMP[comp]
    si = {"asset": asset, "start_time": iso(T), "time_increment": c["ti"], "time_length": c["tl"], "num_simulations": 1000}
    out = generate_simulations(asset=asset, start_time=si["start_time"], time_increment=c["ti"],
                               time_length=c["tl"], num_simulations=1000)
    out = [int(out[0]), int(out[1])] + [list(p) for p in out[2:]]
    v = validate_responses(out, SimulationInput(**si), "0")
    if v != "CORRECT":
        raise ValueError(f"local format check failed: {v}")
    return si, json.dumps(out, separators=(",", ":"))


def send(kp, comp: str, si: dict, out_json: str, T: int, deadline: float):
    """POST one signed submission; retries only where the rules say the slot is not used (429, 503, network)."""
    while True:
        ts = int(now() * 1000)
        u = str(uuid.uuid4())
        body = ('{"v":1,"netuid":50,"simulation_input":' + json.dumps(si, separators=(",", ":")) +
                ',"miner_timestamp_ms":' + str(ts) + ',"simulation_output":' + out_json + '}').encode()
        sig = "0x" + kp.sign(f"{hashlib.sha256(body).hexdigest()}.{u}.{ts}.{VALIDATOR}".encode()).hex()
        headers = {"Content-Type": "application/json", "Content-Encoding": "gzip",
                   "X-Synth-Competition": comp, "X-Synth-Start-Time": si["start_time"],
                   "Epistula-Version": "2", "Epistula-Timestamp": str(ts), "Epistula-Uuid": u,
                   "Epistula-Signed-By": kp.ss58_address, "Epistula-Signed-For": VALIDATOR,
                   "Epistula-Request-Signature": sig}
        gz = gzip.compress(body, compresslevel=6)
        try:
            r = SESSION.post(f"{EP}/v1/submit", data=gz, headers=headers, timeout=max(5.0, deadline - now()))
            code, txt = r.status_code, r.text[:2000]
        except requests.RequestException as e:
            code, txt = -1, repr(e)[:300]
        retry = code in (-1, 429, 503) or (code == 400 and "stale" in txt)
        if retry and now() < deadline - 3:
            time.sleep(2)
            continue
        return code, txt, len(body), len(gz)


def run_job(kp, comp, asset, T, real_send=True):
    c = COMP[comp]
    t0 = time.time()
    try:
        si, out_json = build(comp, asset, T)
    except Exception as e:
        log(f"BUILD_FAIL {comp} {asset} {iso(T)}: {e!r}")
        traceback.print_exc()
        return None
    tb = time.time() - t0
    left = T - now()
    if left < 4:
        log(f"LATE {comp} {asset} {iso(T)} built in {tb:.1f}s, {left:.1f}s left: not sent")
        return None
    if T - now() > c["window"] - 2:  # never before the window opens
        time.sleep(T - now() - (c["window"] - 2))
    if not real_send:
        return si, out_json
    code, txt, nb, ng = send(kp, comp, si, out_json, T, deadline=T)
    verdict = ""
    try:
        j = json.loads(txt)
        v = j.get("verdict") or {}
        rc = j.get("receipt") or {}
        verdict = (f"format={rc.get('format_validation', j.get('format_validation'))} "
                   f"credit_eligible={v.get('credit_eligible')} codes={v.get('codes')}")
        with open(LOG_DIR / "receipts.jsonl", "a") as f:
            f.write(json.dumps({"comp": comp, "asset": asset, "T": T, "code": code, "resp": j}) + "\n")
    except Exception:
        verdict = txt[:300]
    log(f"SENT {comp} {asset} {iso(T)} -> {code} build={tb:.1f}s lead={T - now():.0f}s "
        f"size={nb // 1024}KB/{ng // 1024}KBgz {verdict}")
    return code


def load_hotkey(name: str):
    from bittensor_wallet import Wallet
    kp = Wallet(name="miner", hotkey=name).hotkey
    log(f"hotkey {name}: {kp.ss58_address}")
    return kp


def selftest(kp):
    h = sync_clock()
    log(f"HEALTH {h} clock offset {OFFSET:+.2f}s")
    for comp, asset in (("24h", "SP500"), ("1h", "HYPE")):
        T = int(now() // 60 * 60)            # the minute that has just started: all its inputs exist
        t0 = time.time()
        si, out_json = build(comp, asset, T)
        log(f"BUILD_OK {comp} {asset}: {len(out_json) // 1024}KB in {time.time() - t0:.1f}s (not sent)")
    T = int(math.ceil((now() + 30) / 60) * 60)
    time.sleep(max(0.0, T - now() - LEAD["BTC"]))
    log(f"TEST SEND 1h BTC round {iso(T)}")
    code = run_job(kp, "1h", "BTC", T)
    log("SELFTEST " + ("OK" if code in (202, 409) else f"FAILED (code {code})"))
    return 0 if code in (202, 409) else 1


def loop(kp):
    done = set()
    last_sync = 0.0
    while True:
        if time.time() - last_sync > 600:
            try:
                sync_clock()
            except Exception as e:
                log(f"health failed: {e!r}")
            last_sync = time.time()
        t = now()
        due = []
        for T in range(int(math.ceil(t / 60) * 60), int(t) + 300, 60):
            for comp, asset in jobs_for(T):
                if (comp, asset, T) not in done and t >= T - LEAD[asset]:
                    due.append((T, comp, asset))
        if not due:
            time.sleep(0.5)
            continue
        T, comp, asset = min(due)
        done.add((comp, asset, T))
        if len(done) > 5000:
            done = {k for k in done if k[2] > t - 3600}
        run_job(kp, comp, asset, T)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--hotkey", default="synth")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    key = load_hotkey(a.hotkey)
    if a.selftest:
        sys.exit(selftest(key))
    sync_clock()
    log(f"push miner started, clock offset {OFFSET:+.2f}s, endpoint {EP}")
    loop(key)
