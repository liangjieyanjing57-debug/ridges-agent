"""SN118: dump public history (leaderboard, activity, ledger epochs, agent summaries) as JSON lines for offline analysis."""
import json, time, urllib.request, urllib.parse
B = "https://platform-api.heyditto.ai/api/v1/public"
def get(p):
    err = None
    for i in range(3):
        try:
            r = urllib.request.urlopen(urllib.request.Request(B + p, headers={"User-Agent": "sn118-hist"}), timeout=40)
            return json.loads(r.read())
        except Exception as e:
            err = e; time.sleep(4)
    return {"error": str(err), "path": p}
def dump(name, obj):
    print("@@" + name + "@@" + json.dumps(obj, ensure_ascii=False))
lb = get("/leaderboard"); dump("leaderboard", lb)
for p in ["/activity", "/activity?limit=500", "/ledger-epochs", "/ledger-epochs?limit=200", "/bench/timeline",
          "/bench/rollout", "/submission-terms", "/first-seen/checkpoints", "/miners/", "/operations", "/bounties"]:
    dump(p, get(p)); time.sleep(0.6)
ids = []
for e in (lb.get("entries") or []):
    ids.append(e.get("agent_id"))
    for m in ((e.get("submission_family") or {}).get("members") or []):
        ids.append(m.get("agent_id"))
seen = set()
for a in ids:
    if not a or a in seen: continue
    seen.add(a)
    dump("summary/" + a, get(f"/agent/{a}/summary")); time.sleep(0.5)
print("@@done@@", len(seen))
