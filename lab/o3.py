"""Public leaderboard API: model spend of a run against its score (numbers only)."""
import json, urllib.request, os, time, concurrent.futures as cf
B = "https://api.oroagents.com"; os.makedirs("out", exist_ok=True)
def j(p):
    for k in range(5):
        try: return json.loads(urllib.request.urlopen(urllib.request.Request(B + p, headers={"User-Agent": "python", "Accept": "application/json"}), timeout=60).read())
        except Exception as e: err = repr(e)[:160]; time.sleep(4 * (k + 1))
    print("ERR", p, err); return None
h = j("/v1/public/races/history?limit=8")["races"]; V = {}
for r in h[:6]:
    d = j(f"/v1/public/races/{r['race_id']}")
    for q in d["qualifiers"]: V[q["agent_version_id"]] = (q["agent_name"], q["miner_hotkey"][:8])
print("versions", len(V), flush=True); out = []
def one(v):
    x = j(f"/v1/public/agent-versions/{v}/runs"); time.sleep(0.4)
    return [{"v": v, "name": V[v][0], "hk": V[v][1], "phase": z.get("phase"), "race": z.get("race_number"), "score": z.get("validator_score"), "usd": (z.get("sandbox_metadata") or {}).get("inference_cost_usd"),
             "sec": (z.get("sandbox_metadata") or {}).get("duration_seconds"), "calls": z.get("inference_total"), "fail": z.get("inference_failure_count"), "st": z.get("status"), "why": z.get("failure_reason"),
             "oc": (z.get("score_components_summary") or {}).get("outcome_counts"), "n": (z.get("score_components_summary") or {}).get("task_count")} for z in (x or [])]
with cf.ThreadPoolExecutor(3) as ex:
    for a in ex.map(one, list(V)): out += a
json.dump(out, open("out/o3.json", "w")); print("runs", len(out))
