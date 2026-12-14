"""Hone dashboard aggregates per validator over the last 24 h (public, read-only)."""
import json, os, urllib.request, urllib.parse
OUT = "stats/cand3/honedash"; os.makedirs(OUT, exist_ok=True)
def get(u, t=60):
    with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 (research)"}), timeout=t) as r:
        return json.loads(r.read())
cfg = get("https://honedashboard.com/api/config")
json.dump(cfg, open(f"{OUT}/config.json", "w"))
allrows = {}
for v in cfg.get("validators", []):
    q = urllib.parse.urlencode({"validator": v["hotkey"], "window_minutes": 1440})
    try:
        p = get(f"https://honedashboard.com/api/aggregates?{q}")
        allrows[v["hotkey"]] = {"name": v.get("name"), "payload": p}
        rows = p.get("aggregates", [])
        print("HONEAGG", v.get("name"), "rows", len(rows), "keys", list(rows[0].keys()) if rows else None)
        if rows: print("HONEAGG sample", json.dumps(rows[0])[:500])
    except Exception as e:
        print("HONEAGG fail", v.get("name"), repr(e)[:120])
json.dump(allrows, open(f"{OUT}/aggregates_1440.json", "w"))
