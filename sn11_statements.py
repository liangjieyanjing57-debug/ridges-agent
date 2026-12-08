"""SN11: read the public per-tempo settlement statements (the README invites anyone to check them).

Saves a compact summary per tempo: price per reference-unit-hour, pool value, and per coldkey/hotkey the
verified unit-hours and allocation. No signatures are stored. Read-only.
"""
import json
import os
import time
import urllib.request

API = "https://provider.trajrl.com/api/subnet/v1/tempo/"


def get(path):
    req = urllib.request.Request(API + path, headers={"Accept": "application/json", "User-Agent": "sn11-public-statement-reader"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def summarize(env):
    res = json.loads(env["result_json"])
    rows = []
    for acc in res.get("accounts", []):
        for h in acc.get("hotkeys", []):
            muh = sum(int(s.get("muh", 0)) for s in h.get("supply", []))
            specs = sorted({s.get("spec") for s in h.get("supply", [])})
            rows.append({"ck": acc["coldkey"][:8], "hk": h["hotkey"][:8], "uid": h.get("uid"), "muh": muh,
                         "specs": specs, "alloc_uusd": int(h.get("alloc_uusd", 0)),
                         "pen_uusd": int(acc.get("penalties_uusd", 0)), "opening_uusd": int(acc.get("opening_uusd", 0))})
    return {"tempo": res["tempo"], "window": res.get("window"), "rule": res.get("rule_version"),
            "prices": res.get("prices"), "emission": res.get("emission"), "recycle": res.get("recycle", {}).get("alloc_uusd"),
            "exceptions": res.get("exceptions"), "rows": rows}


def main():
    os.makedirs("out", exist_ok=True)
    out = {"ok": False, "tempos": []}
    try:
        latest = get("latest")
        t_latest = json.loads(latest["result_json"])["tempo"]
        out["latest_tempo"] = t_latest
        out["tempos"].append(summarize(latest))
        for t in range(t_latest - 1, t_latest - 241, -1):
            try:
                out["tempos"].append(summarize(get(str(t))))
            except Exception as e:  # missing tempo or rate limit
                out.setdefault("missing", []).append([t, repr(e)[:120]])
            time.sleep(0.2)
        out["ok"] = True
    except Exception as e:
        out["err"] = repr(e)[:800]
    json.dump(out, open("out/sn11_statements.json", "w"))
    print("ok", out["ok"], "latest", out.get("latest_tempo"), "got", len(out["tempos"]), "missing", len(out.get("missing", [])), out.get("err", ""))


main()
