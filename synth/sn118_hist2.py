"""SN118: full submission activity (all pages) + generator competition (dueling) state."""
import json, time, urllib.request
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
rows = []
first = get("/activity?page=1")
pages = int(first.get("total_pages") or 1)
rows += first.get("entries") or []
for pg in range(2, pages + 1):
    d = get(f"/activity?page={pg}")
    e = d.get("entries") or []
    if not e: print("@@warn@@", pg, json.dumps(d)[:200]); 
    rows += e
    time.sleep(0.35)
keep = ["agent_id","miner_hotkey","miner_uid","name","version","status","submitted_at","last_scored_at","score_count","provisional_composite","preserved_composite","duplicate_of","review_reason","era_change"]
slim = []
for r in rows:
    x = {k: r.get(k) for k in keep}
    ar = r.get("artifact_release") or {}
    x["bench_version"] = ar.get("bench_version"); x["crowned_at"] = ar.get("crowned_at")
    x["composite"] = r.get("composite") or r.get("score_composite")
    slim.append(x)
print("@@activity_all@@" + json.dumps(slim, ensure_ascii=False))
for p in ["/dueling", "/dueling/seasons", "/dueling/generator-sources", "/submission-terms/generator"]:
    print("@@" + p + "@@" + json.dumps(get(p), ensure_ascii=False)); time.sleep(0.5)
print("@@done@@", len(rows), pages)
