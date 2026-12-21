"""SN28 gm: full leaderboard + per-miner lifetime earnings history (to see how fast newcomers ramp), products, routes, epochs."""
import json, time, urllib.request
REG = "https://registry.saygm.com"
def get(url):
    err = None
    for i in range(3):
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "sn28-check"}), timeout=30)
            b = r.read()
            try: return json.loads(b)
            except Exception: return {"_text": b[:3000].decode("utf-8", "replace")}
        except Exception as e:
            err = e; time.sleep(2)
    return {"error": str(err), "url": url}
lb = get(REG + "/leaderboard")
print("@@leaderboard@@" + json.dumps(lb))
print("@@epochs@@" + json.dumps(get(REG + "/epochs")))
print("@@products@@" + json.dumps(get(REG + "/products")))
for p in ["/miners/products/routes", "/miners/products/sources", "/routes", "/sources", "/pricing", "/offers"]:
    print(f"@@{p}@@" + json.dumps(get(REG + p))[:20000])
hks = [e.get("miner_hotkey") for e in (lb.get("entries") or []) if e.get("miner_hotkey")]
for h in hks:
    print(f"@@earn/{h}@@" + json.dumps(get(f"{REG}/miners/{h}/earnings")))
    time.sleep(0.25)
print("@@done@@", len(hks))
