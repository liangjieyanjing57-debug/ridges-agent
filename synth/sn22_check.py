"""SN22 Desearch: public task-API numbers for crawl and embed (shares, queue, throughput)."""
import json, time, urllib.request
B = "https://api-22.desearch.ai"
def get(p):
    for i in range(3):
        try:
            r = urllib.request.urlopen(urllib.request.Request(B + p, headers={"User-Agent": "sn22-check"}), timeout=30)
            return json.loads(r.read())
        except Exception as e:
            err = e; time.sleep(3)
    return {"error": str(err)}
def show(name, obj, n=6000):
    s = json.dumps(obj, ensure_ascii=False)
    print(f"=== {name} ({len(s)} chars)"); print(s[:n])
show("health", get("/v1/health"), 3000)
for k in ("embed", "crawl"):
    show(f"overview {k}", get(f"/v1/overview?kind={k}"), 5000)
    show(f"hours {k}", get(f"/v1/stats/hours?kind={k}"), 5000)
show("shares", get("/v1/shares"), 8000)
for k in ("embed", "crawl"):
    rows, before = [], None
    for _ in range(5):
        q = f"/v1/miners?kind={k}&limit=100" + (f"&before={before}" if before else "")
        d = get(q)
        items = d.get("items") or d.get("miners") or (d if isinstance(d, list) else [])
        rows += items
        before = d.get("next") if isinstance(d, dict) else None
        if not before: break
    print(f"=== miners {k}: {len(rows)}")
    if rows: print("keys:", sorted(rows[0].keys()))
    for r in rows[:60]: print(json.dumps(r, ensure_ascii=False)[:400])
