"""Public Hyperliquid candles of the scorer's thin markets (the API serves the last 5000 of each interval): prices, volume, number of trades."""
import json, os, time, urllib.request
import numpy as np, pandas as pd
C = {"XAU": "xyz:GOLD", "NVDAX": "xyz:NVDA", "TSLAX": "xyz:TSLA", "AAPLX": "xyz:AAPL", "GOOGLX": "xyz:GOOGL", "SP500": "xyz:SP500", "SPCX": "xyz:SPCX", "WTIOIL": "xyz:CL", "HYPE": "@107", "HYPEP": "HYPE", "BTC": "BTC", "ETH": "ETH", "SOL": "SOL", "XRP": "XRP"}


def get(coin, iv, s, e):
    for k in range(6):
        try: return json.loads(urllib.request.urlopen(urllib.request.Request("https://api.hyperliquid.xyz/info", data=json.dumps({"type": "candleSnapshot", "req": {"coin": coin, "interval": iv, "startTime": s, "endTime": e}}).encode(), headers={"Content-Type": "application/json"}), timeout=30).read())
        except Exception as x: err = x; time.sleep(2 + 3 * k)
    print("fail", coin, iv, repr(err)[:120], flush=True); return []


os.makedirs("pub", exist_ok=True); now = int(time.time() * 1000)
for iv, m in (("1m", 1), ("5m", 5), ("15m", 15), ("1h", 60)):
    out = []
    for a, c in C.items():
        s = now - 5000 * m * 60000; got = {}
        for _ in range(12):
            r = get(c, iv, s, now)
            if not r: break
            for x in r: got[x["t"]] = (int(x["t"]) // 1000, float(x["o"]), float(x["h"]), float(x["l"]), float(x["c"]), float(x["v"]), int(x["n"]))
            n = int(r[-1]["t"]) + m * 60000
            if n >= now - m * 60000 or len(r) < 400: break
            s = n; time.sleep(.3)
        d = pd.DataFrame(sorted(got.values()), columns=["t", "o", "h", "l", "c", "v", "n"]); d["asset"] = a; out.append(d); print(iv, a, len(d), pd.Timestamp(d.t.min(), unit="s") if len(d) else "", flush=True)
    pd.concat(out).to_parquet(f"pub/hl_{iv}.parquet", index=False, compression="zstd")
print("done")
