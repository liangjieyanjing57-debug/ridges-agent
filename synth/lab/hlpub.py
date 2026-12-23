"""Public Hyperliquid data of the stock, index and commodity markets: candles of every interval as far back as the API goes, hourly funding and premium history, one snapshot of the market contexts. Research data only."""
import json, os, time, urllib.request
import numpy as np, pandas as pd
U = "https://api.hyperliquid.xyz/info"; os.makedirs("pub", exist_ok=True); now = int(time.time() * 1000); t0 = time.time()


def post(b, tries=7):
    err = None
    for k in range(tries):
        try: return json.loads(urllib.request.urlopen(urllib.request.Request(U, data=json.dumps(b).encode(), headers={"Content-Type": "application/json"}), timeout=40).read())
        except Exception as x: err = x; time.sleep(3 + 5 * k)
    print("fail", str(b)[:140], repr(err)[:120], flush=True); return []


ctx = post({"type": "metaAndAssetCtxs", "dex": "xyz"}); json.dump(dict(t=int(time.time()), ctx=ctx), open("pub/ctx.json", "w"))
u = ctx[0]["universe"]; c = pd.DataFrame(ctx[1]); c["name"] = [x["name"] for x in u]; c["vlm"] = c.dayNtlVlm.astype(float); print(len(u), "markets"); print(c.sort_values("vlm", ascending=False)[["name", "vlm", "openInterest", "funding", "premium", "oraclePx", "markPx", "midPx"]].head(45).to_string(index=False), flush=True)
need = ["xyz:GOLD", "xyz:NVDA", "xyz:TSLA", "xyz:AAPL", "xyz:GOOGL", "xyz:SP500", "xyz:SPCX", "xyz:CL"]; top = need + [n for n in c.sort_values("vlm", ascending=False).name if n not in need][:32]; print("chosen", top, flush=True)
R = []
for coin in top:
    line = []
    for iv, m in (("4h", 240), ("2h", 120), ("1h", 60), ("30m", 30), ("15m", 15), ("5m", 5)):
        s = now - 5000 * m * 60000; got = {}
        for _ in range(14):
            r = post({"type": "candleSnapshot", "req": {"coin": coin, "interval": iv, "startTime": s, "endTime": now}})
            if not r: break
            for x in r: got[int(x["t"]) // 1000] = (coin, iv, int(x["t"]) // 1000, float(x["o"]), float(x["h"]), float(x["l"]), float(x["c"]), float(x["v"]), int(x["n"]))
            n = int(r[-1]["t"]) + m * 60000
            if n >= now - m * 60000 or n <= s: break
            s = n; time.sleep(.6)
        R += list(got.values()); line.append(f"{iv} {len(got)} from {pd.Timestamp(min(got), unit='s'):%m-%d}" if got else f"{iv} -"); time.sleep(.9)
    print(coin, " | ".join(line), f"{time.time()-t0:.0f}s", flush=True)
pd.DataFrame(R, columns=["coin", "iv", "t", "o", "h", "l", "c", "v", "n"]).to_parquet("pub/hlcandles.parquet", index=False, compression="zstd"); F = []
for coin in top:
    s = int(pd.Timestamp("2025-10-01").timestamp() * 1000); k = 0
    while s < now and k < 60:
        r = post({"type": "fundingHistory", "coin": coin, "startTime": s}); k += 1
        if not r: break
        F += [(coin, int(x["time"]) // 1000, float(x["fundingRate"]), float(x["premium"])) for x in r]; n = int(r[-1]["time"]) + 1
        if n <= s or len(r) < 400: break
        s = n; time.sleep(1.1)
    print("funding", coin, k, len(F), f"{time.time()-t0:.0f}s", flush=True)
pd.DataFrame(F, columns=["coin", "t", "funding", "premium"]).drop_duplicates(["coin", "t"]).to_parquet("pub/hlfunding.parquet", index=False, compression="zstd"); print("done", f"{time.time()-t0:.0f}s")
