"""Public leaderboard API: race history, scores per entry, allowed models (numbers only)."""
import json, urllib.request, collections, os, time
B = "https://api.oroagents.com"; os.makedirs("out", exist_ok=True)
def j(p):
    for k in range(4):
        try: return json.loads(urllib.request.urlopen(urllib.request.Request(B + p, headers={"User-Agent": "python", "Accept": "application/json"}), timeout=60).read())
        except Exception as e:
            err = repr(e)[:160]; time.sleep(3 * (k + 1))
    print("ERR", p, err); return None
S = {}
for n, p in (("top", "/v1/public/top"), ("tophist", "/v1/public/top/history"), ("payout", "/v1/public/top-miner-payout"), ("suite", "/v1/public/suites/current"), ("cur", "/v1/public/races/current"),
             ("hist", "/v1/public/races/history?limit=50"), ("models", "/v1/public/inference/models?provider=openrouter"), ("validators", "/v1/public/validators")):
    S[n] = j(p); print("=====", n, json.dumps(S[n])[:2500], flush=True)
h = S["hist"]; items = h.get("races") or h.get("items") or h.get("results") or (h if isinstance(h, list) else [])
print("races", len(items), list(items[0].keys()) if items else None)
S["race"] = {}
for r in items[:14]:
    rid = r.get("race_id") or r.get("id"); d = j(f"/v1/public/races/{rid}"); S["race"][rid] = d
    if d: print("RACE", rid, {k: (v if not isinstance(v, (list, dict)) else f"<{type(v).__name__} {len(v)}>") for k, v in d.items()}, flush=True)
    v = j(f"/v1/public/races/{rid}/validator-variance"); S["race"][str(rid) + "_var"] = v
    time.sleep(1)
t = S["top"]["top_agent_version_id"]
for p in (f"/v1/public/agent-versions/{t}", f"/v1/public/agent-versions/{t}/runs"):
    S[p] = j(p); print("=====", p, json.dumps(S[p])[:3000])
json.dump(S, open("out/o2.json", "w"))
