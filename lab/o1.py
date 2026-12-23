"""Public leaderboard API of a shopping-agent competition: endpoints and summary numbers only (no code is stored)."""
import json, urllib.request, re, collections, os
B = "https://api.oroagents.com"
def get(p):
    r = urllib.request.Request(B + p if p.startswith("/") else p, headers={"User-Agent": "python", "Accept": "application/json"})
    return urllib.request.urlopen(r, timeout=60).read()
def j(p):
    try: return json.loads(get(p))
    except Exception as e: print("ERR", p, repr(e)[:160]); return None
o = j("/openapi.json")
if o:
    for p, m in o["paths"].items():
        if "public" in p: print(p, {k: (v.get("summary"), [q["name"] for q in v.get("parameters", [])]) for k, v in m.items()})
for p in ("/v1/public/top", "/v1/public/races?limit=20", "/v1/public/races", "/v1/public/race/current", "/v1/public/stats", "/v1/public/config"):
    x = j(p)
    if x is not None: print("=====", p, json.dumps(x)[:3000])
