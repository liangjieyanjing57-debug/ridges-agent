"""Hourly and 15-minute candles of the Hyperliquid markets that the scorer uses (as far back as the public API goes) next to
Binance futures prices of the same names. Public prices only."""
import json, os, sys, time, urllib.request
import numpy as np, pandas as pd
sys.path[:0] = ["synth/lab"]
import clib as L
HL = "https://api.hyperliquid.xyz/info"
C = {"HYPE": "@107", "XAU": "xyz:GOLD", "NVDAX": "xyz:NVDA", "TSLAX": "xyz:TSLA", "AAPLX": "xyz:AAPL", "GOOGLX": "xyz:GOOGL", "SP500": "xyz:SP500", "SPCX": "xyz:SPCX", "WTIOIL": "xyz:CL",
     "XAG": "xyz:SILVER", "AMZN": "xyz:AMZN", "META": "xyz:META", "MSFT": "xyz:MSFT", "COIN": "xyz:COIN", "HOOD": "xyz:HOOD", "INTC": "xyz:INTC", "MSTR": "xyz:MSTR", "BZ": "xyz:BRENTOIL"}
out = "labdata/m_24h_eq"; os.makedirs(out, exist_ok=True); rows = []
for a, c in C.items():
    for iv, sec in (("1h", 3600), ("15m", 900), ("5m", 300)):
        e = int(time.time()); s = e - 5000 * sec; n0 = len(rows)
        for k in range(12):
            try:
                r = urllib.request.urlopen(urllib.request.Request(HL, data=json.dumps({"type": "candleSnapshot", "req": {"coin": c, "interval": iv, "startTime": s * 1000, "endTime": e * 1000}}).encode(), headers={"Content-Type": "application/json"}), timeout=30).read(); j = json.loads(r)
            except Exception as x:
                print(a, iv, repr(x)[:120]); time.sleep(5); continue
            if not j: break
            rows += [(a, iv, int(q["t"]) // 1000, float(q["o"]), float(q["h"]), float(q["l"]), float(q["c"]), float(q["v"]), int(q["n"])) for q in j]; n = int(j[-1]["t"]) // 1000 + sec
            if n >= e or n <= s: break
            s = n; time.sleep(.3)
        g = rows[n0:]; print(a, iv, len(g), str(pd.Timestamp(g[0][2], unit="s")) if g else "-", str(pd.Timestamp(g[-1][2], unit="s")) if g else "-", flush=True); time.sleep(.5)
pd.DataFrame(rows, columns=["a", "iv", "t", "o", "h", "l", "c", "v", "n"]).drop_duplicates(["a", "iv", "t"]).to_parquet(f"{out}/hl.parquet", index=False)
M = {"XAU": ("XAU", "2025-12"), "SP500": ("SPY", "2026-04"), "NVDAX": ("NVDA", "2026-03"), "GOOGLX": ("GOOGL", "2026-03"), "TSLAX": ("TSLA", "2026-01"), "AAPLX": ("AAPL", "2026-04"), "WTIOIL": ("CL", "2026-04"), "SPCX": ("SPCX", "2026-05"),
     "AMZN": ("AMZN", "2026-02"), "META": ("META", "2026-03"), "MSFT": ("MSFT", "2026-04"), "COIN": ("COIN", "2026-02"), "HOOD": ("HOOD", "2026-02"), "INTC": ("INTC", "2026-02"), "MSTR": ("MSTR", "2026-02"), "XAG": ("XAG", "2026-01"), "BZ": ("BZ", "2026-04")}
B = []
for a, (s, m) in M.items():
    d = L.load(s, m0=m, market="um"); d = d[d["t"] % 300 == 240][["t", "close"]].copy(); d["t"] += 60; d["a"] = a; B.append(d)      # price at the 5-minute mark t
pd.concat(B, ignore_index=True).to_parquet(f"{out}/bn5.parquet", index=False); print("done")
