"""Public exchange data: all perp venues of one exchange, markets with the same underlying, funding and size (no keys)."""
import json, urllib.request, time, collections, os, re
U = "https://api.hyperliquid.xyz/info"; os.makedirs("out", exist_ok=True)
def q(b):
    for k in range(5):
        try: return json.loads(urllib.request.urlopen(urllib.request.Request(U, data=json.dumps(b).encode(), headers={"Content-Type": "application/json"}), timeout=40).read())
        except Exception as e: err = repr(e)[:120]; time.sleep(2 * (k + 1))
    print("ERR", b, err); return None
dx = q({"type": "perpDexs"}); names = [""] + [d["name"] for d in dx if d]
print("venues", names); A = []
for d in names:
    m = q({"type": "metaAndAssetCtxs", "dex": d}); time.sleep(0.4)
    if not m: continue
    ct = m[0].get("collateralToken")
    for u, c in zip(m[0]["universe"], m[1]):
        if u.get("isDelisted"): continue
        n = u["name"]; base = n.split(":")[-1].upper()
        A.append(dict(dex=d or "main", coin=n, base=base, coll=ct, lev=u.get("maxLeverage"), fund=float(c.get("funding") or 0), oi=float(c.get("openInterest") or 0) * float(c.get("markPx") or 0), vol=float(c.get("dayNtlVlm") or 0), mark=float(c.get("markPx") or 0), mode=u.get("marginMode"), growth=u.get("growthMode")))
print("markets", len(A), collections.Counter(a["dex"] for a in A)); json.dump(A, open("out/k1.json", "w"))
G = collections.defaultdict(list)
al = {"XAU": "GOLD", "PAXG": "GOLD", "XAUT": "GOLD", "XAG": "SILVER", "USA500": "SP500", "US500": "SP500", "SPX500": "SP500", "S&P500": "SP500", "USTECH": "NDX", "XYZ100": "NDX", "USA100": "NDX", "NAS100": "NDX", "WTI": "CL", "OIL": "CL", "USOIL": "CL", "SMALL2000": "R2K"}
for a in A: G[al.get(a["base"], a["base"])].append(a)
for b, l in sorted(G.items(), key=lambda kv: -min(sorted([x["vol"] for x in kv[1]], reverse=True)[:2])):
    if len(l) >= 2 and sorted([x["vol"] for x in l], reverse=True)[1] > 2e5:
        print(b, " | ".join("%s vol $%.1fM oi $%.1fM fund %.1f%%/y lev %s coll %s mark %.6g" % (x["coin"] if ":" in x["coin"] else "main:" + x["coin"], x["vol"] / 1e6, x["oi"] / 1e6, x["fund"] * 24 * 365 * 100, x["lev"], x["coll"], x["mark"]) for x in sorted(l, key=lambda x: -x["vol"])[:5]))
