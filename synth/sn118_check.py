"""SN118 HeyDitto: public leaderboard, bench config, submission terms (bar to beat, paid slots, entrants)."""
import json, time, urllib.request
B = "https://platform-api.heyditto.ai/api/v1/public"
def get(p):
    err = None
    for i in range(3):
        try:
            r = urllib.request.urlopen(urllib.request.Request(B + p, headers={"User-Agent": "sn118-check"}), timeout=30)
            return json.loads(r.read())
        except Exception as e:
            err = e; time.sleep(3)
    return {"error": str(err)}
def show(name, obj, n=7000):
    s = json.dumps(obj, ensure_ascii=False)
    print(f"=== {name} ({len(s)} chars)"); print(s[:n])
lb = get("/leaderboard")
show("leaderboard keys", list(lb.keys()) if isinstance(lb, dict) else type(lb).__name__, 2000)
if isinstance(lb, dict):
    for k, v in lb.items():
        if isinstance(v, list):
            print(f"--- {k}: {len(v)} rows")
            for row in v[:25]:
                print(json.dumps(row, ensure_ascii=False)[:600])
        else:
            show(f"leaderboard.{k}", v, 2500)
show("bench/config", get("/bench/config"), 4000)
show("submission-terms", get("/submission-terms"), 3000)
show("weights", get("/weights"), 3000)
show("activity", get("/activity"), 4000)
