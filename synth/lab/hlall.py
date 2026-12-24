"""Public Hyperliquid data of all markets outside the main list: hourly candles and hourly funding since FROM, one snapshot of the market contexts. Research data only."""
import json, os, time, urllib.request
import pandas as pd
U = "https://api.hyperliquid.xyz/info"; os.makedirs("pub", exist_ok=True); now = int(time.time() * 1000); t0 = time.time(); FROM = int(pd.Timestamp(os.environ.get("FROM", "2026-09-15")).timestamp() * 1000)


def post(b, tries=8):
    err = None
    for k in range(tries):
        try: return json.loads(urllib.request.urlopen(urllib.request.Request(U, data=json.dumps(b).encode(), headers={"Content-Type": "application/json"}), timeout=40).read())
        except Exception as x: err = x; time.sleep(4 + 6 * k)
    print("fail", str(b)[:140], repr(err)[:120], flush=True); return []


M = []
for d in ("xyz", "io", "para", "mkts", "flx", "vntl", "hyna", "km", "cash", "abcd"):
    m = post({"type": "metaAndAssetCtxs", "dex": d}); time.sleep(1)
    if not m: continue
    for u, c in zip(m[0]["universe"], m[1]):
        if not u.get("isDelisted"): M.append(dict(coin=u["name"], dex=d, szd=u.get("szDecimals"), lev=u.get("maxLeverage"), growth=u.get("growthMode"), vol=float(c.get("dayNtlVlm") or 0), oi=float(c.get("openInterest") or 0) * float(c.get("markPx") or 0), funding=float(c.get("funding") or 0), oracle=c.get("oraclePx"), mark=c.get("markPx"), mid=c.get("midPx")))
json.dump(dict(t=int(time.time()), markets=M), open("pub/markets.json", "w")); print("markets", len(M), flush=True); R, F = [], []
for i, q in enumerate(M):
    coin = q["coin"]; s = FROM; got = {}
    for _ in range(4):
        r = post({"type": "candleSnapshot", "req": {"coin": coin, "interval": "1h", "startTime": s, "endTime": now}}); time.sleep(1.2)
        if not r: break
        for x in r: got[int(x["t"]) // 1000] = (coin, int(x["t"]) // 1000, float(x["o"]), float(x["h"]), float(x["l"]), float(x["c"]), float(x["v"]), int(x["n"]))
        n = int(r[-1]["t"]) + 3600000
        if n >= now - 3600000 or n <= s: break
        s = n
    R += list(got.values()); s = max(FROM, min(got) * 1000 if got else FROM); k = n0 = 0
    while s < now and k < 12:
        r = post({"type": "fundingHistory", "coin": coin, "startTime": s}); k += 1; time.sleep(1.3)
        if not r: break
        F += [(coin, int(x["time"]) // 1000, float(x["fundingRate"]), float(x["premium"])) for x in r]; n0 += len(r); n = int(r[-1]["time"]) + 1
        if n <= s or len(r) < 400: break
        s = n
    if i % 10 == 0: print(i, coin, "candles", len(got), "funding", n0, f"{time.time() - t0:.0f}s", flush=True)
pd.DataFrame(R, columns=["coin", "t", "o", "h", "l", "c", "v", "n"]).to_parquet("pub/candles1h.parquet", index=False, compression="zstd")
pd.DataFrame(F, columns=["coin", "t", "funding", "premium"]).drop_duplicates(["coin", "t"]).to_parquet("pub/funding.parquet", index=False, compression="zstd"); print("done", len(R), len(F), f"{time.time() - t0:.0f}s")
