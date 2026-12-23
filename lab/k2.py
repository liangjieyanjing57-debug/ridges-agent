"""Public exchange data: hourly closes and funding of markets quoted on two venues; account records of two public addresses."""
import json, urllib.request, time, os, collections
U = "https://api.hyperliquid.xyz/info"; os.makedirs("out", exist_ok=True)
def q(b, n=6):
    for k in range(n):
        try: return json.loads(urllib.request.urlopen(urllib.request.Request(U, data=json.dumps(b).encode(), headers={"Content-Type": "application/json"}), timeout=40).read())
        except Exception as e: err = repr(e)[:120]; time.sleep(3 * (k + 1))
    print("ERR", str(b)[:120], err, flush=True); return None
lb = json.load(open("lab/addr.json")); NOW = int(time.time() * 1000); D = {}
for a in lb:
    p = q({"type": "portfolio", "user": a}); f = q({"type": "userFillsByTime", "user": a, "startTime": NOW - 33 * 86400000, "aggregateByTime": True}) or []
    st = {}
    for d in ("", "xyz", "io", "para"):
        s = q({"type": "clearinghouseState", "user": a, "dex": d}); st[d or "main"] = [(x["position"]["coin"], x["position"]["szi"], x["position"]["positionValue"], x["position"]["unrealizedPnl"], x["position"]["cumFunding"]["sinceOpen"]) for x in (s or {}).get("assetPositions", [])]
        time.sleep(0.3)
    D[a] = {"portfolio": p, "fills": f, "pos": st}
    c = collections.Counter(x["coin"] for x in f); v = collections.Counter()
    for x in f: v[x["coin"]] += float(x["px"]) * float(x["sz"])
    print("ADDR", a[:10], "fills", len(f), "coins", [(k, n, round(v[k])) for k, n in c.most_common(12)], "taker share %.2f" % (sum(x["crossed"] for x in f) / max(1, len(f))), "closedPnl %.1f" % sum(float(x["closedPnl"]) for x in f), "fees %.1f" % sum(float(x["fee"]) for x in f), "pos", st, flush=True)
    for w in p or []:
        if w[0] in ("perpWeek", "perpMonth", "month"): h = w[1]["pnlHistory"]; e = w[1]["accountValueHistory"]; print("   ", w[0], "pnl", h[0][1], "->", h[-1][1], "points", len(h), "value", e[0][1], "->", e[-1][1], "vlm", w[1].get("vlm"))
json.dump(D, open("out/k2_addr.json", "w"))
A = json.load(open("lab/pairs.json")); P = {}
for c in A:
    x = q({"type": "candleSnapshot", "req": {"coin": c, "interval": "1h", "startTime": NOW - 75 * 86400000, "endTime": NOW}}) or []; time.sleep(0.5)
    fu = []; s = NOW - 75 * 86400000
    while True:
        y = q({"type": "fundingHistory", "coin": c, "startTime": s}) or []; time.sleep(0.5)
        if not y: break
        fu += y; s = y[-1]["time"] + 1
        if len(y) < 500: break
    P[c] = {"c": [(z["t"], float(z["c"]), float(z["v"])) for z in x], "f": [(z["time"], float(z["fundingRate"])) for z in fu]}
    print(c, len(x), len(fu), flush=True)
json.dump(P, open("out/k2_px.json", "w"))
