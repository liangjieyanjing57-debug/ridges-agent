"""SN50 Synth (BX rule): our UID's credit, debt, ramp and weight from the validator's public S3 bucket.

Writes stats/sn50_bx.json. Public data only (no keys): latest/bx_pot_credit.json (one row per uid and pot),
latest/bx_leaderboard.json (BX pay vector) and latest/leaderboard.json (push coverage).
"""
import json
import os
import urllib.request

HK = "5DAATGdHfs3XdtiYgU15wjHnV3nBReuNn8mYGKyNJV8ELXLC"
B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/latest/"


def get(name):
    with urllib.request.urlopen(B + name, timeout=60) as r:
        return json.load(r)


def rows_of(obj):
    """The longest list of dicts that carry a uid, wherever it sits in the document."""
    best = []

    def walk(x):
        nonlocal best
        if isinstance(x, list):
            if x and all(isinstance(r, dict) for r in x[:5]) and "uid" in x[0] and len(x) > len(best):
                best = x
            for r in x[:3]:
                walk(r)
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
    walk(obj)
    return best


def top(obj):
    return {k: v for k, v in obj.items() if not isinstance(v, (list, dict))} if isinstance(obj, dict) else {}


out = {}
try:
    lb = get("bx_leaderboard.json")
    rows = rows_of(lb)
    out["bx_leaderboard_meta"] = top(lb)
    ranked = sorted(rows, key=lambda r: -(r.get("bx_weight") or 0))
    mine = [r for r in ranked if r.get("hotkey") == HK]
    out["uid"] = mine[0]["uid"] if mine else None
    out["bx_row"] = mine[0] if mine else None
    out["rank"] = (ranked.index(mine[0]) + 1) if mine else None
    out["n_rows"] = len(rows)
    out["n_weight_over_0.001"] = sum(1 for r in rows if (r.get("bx_weight") or 0) > 0.001)
    out["weight_rank_14"] = ranked[13].get("bx_weight") if len(ranked) > 13 else None
    out["top5"] = [{"uid": r.get("uid"), "bx_weight": r.get("bx_weight")} for r in ranked[:5]]
except Exception as e:
    out["bx_leaderboard_err"] = repr(e)[:300]
try:
    pc = get("bx_pot_credit.json")
    out["pot_meta"] = top(pc)
    out["pot_rows"] = [r for r in rows_of(pc) if r.get("hotkey") == HK or (out.get("uid") is not None and r.get("uid") == out["uid"])]
except Exception as e:
    out["pot_credit_err"] = repr(e)[:300]
try:
    cl = get("leaderboard.json")
    r = [x for x in rows_of(cl) if x.get("hotkey") == HK]
    out["push_coverage_1h_60min"] = r[0].get("push_coverage_1h_60min") if r else None
    out["coverage_at"] = cl.get("at") if isinstance(cl, dict) else None
except Exception as e:
    out["coverage_err"] = repr(e)[:300]
os.makedirs("stats", exist_ok=True)
json.dump(out, open("stats/sn50_bx.json", "w"), default=str)
print("SN50BX", json.dumps(out, default=str)[:3000])
