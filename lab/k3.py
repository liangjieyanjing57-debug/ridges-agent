"""Public exchange data: all fills of one public address since a date (paged), and its daily profit record."""
import json, urllib.request, time, os, collections, datetime as dt, sys
U = "https://api.hyperliquid.xyz/info"; os.makedirs("out", exist_ok=True)
def q(b, n=6):
    for k in range(n):
        try: return json.loads(urllib.request.urlopen(urllib.request.Request(U, data=json.dumps(b).encode(), headers={"Content-Type": "application/json"}), timeout=40).read())
        except Exception as e: err = repr(e)[:120]; time.sleep(3 * (k + 1))
    print("ERR", str(b)[:120], err, flush=True); return None
A = json.load(open("lab/addr.json")); want = [a for a in A if a.startswith(tuple(sys.argv[2].split(",")))]; S = int(dt.datetime.fromisoformat(sys.argv[1] + "T00:00:00+00:00").timestamp() * 1000); D = {}
for a in want:
    F = {}; s = S
    while True:
        r = q({"type": "userFillsByTime", "user": a, "startTime": s}) or []; time.sleep(0.6)
        new = [x for x in r if x["tid"] not in F]
        for x in new: F[x["tid"]] = x
        if len(r) < 1900 or not new: break
        s = max(x["time"] for x in r)
    L = sorted(F.values(), key=lambda x: x["time"]); D[a] = dict(fills=L, portfolio=q({"type": "portfolio", "user": a}), orders=q({"type": "frontendOpenOrders", "user": a}), funding=q({"type": "userFunding", "user": a, "startTime": S}))
    by = collections.defaultdict(list)
    for x in L: by[dt.datetime.fromtimestamp(x["time"] / 1000, dt.timezone.utc).strftime("%m-%d")].append(x)
    print("=====", a[:10], len(L))
    for d, l in sorted(by.items()):
        v = sum(float(x["px"]) * float(x["sz"]) for x in l); p = sum(float(x["closedPnl"]) for x in l); f = sum(float(x["fee"]) for x in l); bf = sum(float(x.get("builderFee") or 0) for x in l)
        print(d, "fills", len(l), "vol $%.0f" % v, "closed %.2f fee %.2f (builder %.2f) net %.2f" % (p, f, bf, p - f), "taker %d" % sum(x["crossed"] for x in l), "avg $%.1f" % (v / len(l)), collections.Counter(x["coin"] for x in l).most_common(5))
json.dump(D, open("out/k3.json", "w"))
