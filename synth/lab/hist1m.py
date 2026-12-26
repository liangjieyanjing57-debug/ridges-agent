"""One-minute closes of public markets for the longest history that exists (Binance dumps), one file per asset, for offline tests."""
import os, sys, time
import numpy as np, pandas as pd
sys.path[:0] = ["synth/lab"]
import clib as L
os.makedirs("pub", exist_ok=True); last = os.environ.get("LAST_DAY", "2026-12-25"); t0 = time.time()
COINS = {"BTC": "2023-01", "ETH": "2023-01", "SOL": "2023-01", "XRP": "2023-01"}
THIN = {"XAU": "2025-12", "SPY": "2026-04", "NVDA": "2026-03", "GOOGL": "2026-03", "TSLA": "2026-01", "AAPL": "2026-04", "CL": "2026-04", "SPCX": "2026-05", "AMZN": "2026-02", "META": "2026-03",
        "MSFT": "2026-04", "COIN": "2026-02", "HOOD": "2026-02", "INTC": "2026-02", "MSTR": "2026-02", "QQQ": "2026-04", "XAG": "2026-01", "BZ": "2026-04"}
for mk, tab in (("spot", COINS), ("um", THIN)):
    for a, m0 in tab.items():
        try:
            d = L.load(a, m0, mk, last)
            pd.DataFrame({"t": d.t.astype("int64"), "c": d.close.astype("float64").astype("float32"), "n": d.trades.astype("float32"), "v": (d.volume * d.close).astype("float32")}).to_parquet(f"pub/{a}.parquet", index=False, compression="zstd")
            print(a, len(d), pd.Timestamp(int(d.t.iloc[0]), unit="s"), pd.Timestamp(int(d.t.iloc[-1]), unit="s"), f"{time.time()-t0:.0f}s", flush=True)
        except Exception as e: print(a, repr(e)[:300], flush=True)
