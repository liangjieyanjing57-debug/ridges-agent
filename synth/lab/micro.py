"""Second-by-second Binance spot bars (public dumps) condensed to 15-second blocks: log close, sum of squared 1 s and 5 s returns,
range variance of 5 s pieces, quote volume, trades, taker buys, seconds with a price change. Public prices only."""
import concurrent.futures as cf, io, json, os, sys, time, urllib.error, urllib.request, zipfile
import numpy as np, pandas as pd, pyarrow.csv as pc, pyarrow as pa
sys.path[:0] = ["synth/lab"]
import clib as L
a = os.environ["ASSET"]; m0 = os.environ.get("M0", "2024-07"); os.makedirs("micro", exist_ok=True); t0 = time.time()
base = f"{L.V}/spot"; months = [str(p) for p in pd.period_range(m0, "2026-11", freq="M")]; days = [str(x.date()) for x in pd.date_range("2026-12-01", "2026-12-21")]
us = [f"{base}/monthly/klines/{a}USDT/1s/{a}USDT-1s-{m}.zip" for m in months] + [f"{base}/daily/klines/{a}USDT/1s/{a}USDT-1s-{x}.zip" for x in days]
N = ["t", "o", "high", "low", "close", "volume", "ct", "qv", "trades", "tbv", "tbq", "ig"]


def one(u):
    raw = L.fetch(u)
    if raw is None: return u.rsplit("/", 1)[1], None
    z = zipfile.ZipFile(io.BytesIO(raw)); b = z.read(z.namelist()[0]); del raw
    skip = 0 if b[:1].isdigit() else 1
    d = pc.read_csv(io.BytesIO(b), read_options=pc.ReadOptions(column_names=N, skip_rows=skip), convert_options=pc.ConvertOptions(include_columns=["t", "high", "low", "close", "qv", "trades", "tbq"])).to_pandas(); del b
    t = d["t"].to_numpy("int64"); t = np.where(t > 1e14, t // 1_000_000, t // 1000); s = (t[0] // 86400) * 86400; e = (t[-1] // 86400 + 1) * 86400; n = int(e - s); i = t - s
    c = np.full(n, np.nan); c[i] = d["close"].to_numpy(float); hi, lo = np.full(n, np.nan), np.full(n, np.nan); hi[i] = d["high"]; lo[i] = d["low"]; q, k, tb = np.zeros(n), np.zeros(n), np.zeros(n); q[i] = d["qv"]; k[i] = d["trades"]; tb[i] = d["tbq"]
    c = pd.Series(c).ffill().bfill().to_numpy(); hi = np.where(np.isfinite(hi), hi, c); lo = np.where(np.isfinite(lo), lo, c); lc = np.log(c); r1 = np.diff(lc, prepend=lc[0]); l5 = lc[4::5]; r5 = np.diff(l5, prepend=lc[0])
    H5, L5 = hi.reshape(-1, 5).max(1), lo.reshape(-1, 5).min(1); p5 = np.log(H5 / L5) ** 2 / (4 * np.log(2)); S = lambda x, w: x.reshape(-1, w).sum(1).astype("float32")
    return u.rsplit("/", 1)[1], pd.DataFrame({"t": np.arange(s, e, 15), "lc": lc[14::15], "r1": S(r1 ** 2, 15), "r5": S(r5 ** 2, 3), "p5": S(p5, 3), "q": S(q, 15), "n": S(k, 15), "tb": S(tb, 15), "nz": S((r1 != 0) * 1.0, 15), "gap": np.float32(n - len(i))})


with cf.ThreadPoolExecutor(4) as ex: R = list(ex.map(one, us))
print(a, "missing", [u for u, d in R if d is None][:40], f"{time.time()-t0:.0f}s"); D = [d for _, d in R if d is not None]
if D:
    D = pd.concat(D, ignore_index=True).drop_duplicates("t").sort_values("t"); print(a, len(D), "blocks", pd.Timestamp(int(D["t"].iloc[0]), unit="s"), pd.Timestamp(int(D["t"].iloc[-1]), unit="s"), "seconds without a bar", int(D.groupby("gap").size().index.max()), "steps not 15 s", int((np.diff(D["t"]) != 15).sum()))
    D.drop(columns="gap").to_parquet(f"micro/{a}.parquet", index=False, compression="zstd"); print("size", os.path.getsize(f"micro/{a}.parquet") // 1_000_000, "MB", f"{time.time()-t0:.0f}s")
