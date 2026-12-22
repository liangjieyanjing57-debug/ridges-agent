"""Public Binance derivatives data for research: one-minute futures bars, five-minute open-interest metrics, order-book depth, premium
index and the options volatility index, December 2026. Written as compact parquet files. Public dumps only."""
import concurrent.futures as cf, io, os, sys, zipfile
import numpy as np, pandas as pd
sys.path[:0] = ["synth/lab"]
import clib as L
A, B = os.environ.get("FROM", "2026-11-28"), os.environ.get("TO", "2026-12-21"); D = [str(x.date()) for x in pd.date_range(A, B)]; V = L.V; os.makedirs("pub", exist_ok=True)
CO = ["BTC", "ETH", "SOL", "XRP", "HYPE"]; EQ = ["SPY", "QQQ", "XAU", "CL", "NVDA", "COIN", "MSTR"]


def table(u):
    r = L.fetch(u, tries=3)
    if r is None: return None
    z = zipfile.ZipFile(io.BytesIO(r)); return pd.read_csv(z.open(z.namelist()[0]), low_memory=False)


def many(f, xs):
    with cf.ThreadPoolExecutor(12) as ex: return list(ex.map(f, xs))


def bars(sym, kind="klines", root="futures/um"):
    q = many(lambda d: table(f"{V}/{root}/daily/{kind}/{sym}/1m/{sym}-1m-{d}.zip"), D); n = sum(x is not None for x in q)
    if not n: print(kind, sym, "none"); return None
    out = []
    for x in q:
        if x is None: continue
        if not str(x.columns[0]).startswith("open"): x = pd.concat([pd.DataFrame([x.columns.tolist()], columns=range(x.shape[1])), x.set_axis(range(x.shape[1]), axis=1)])
        x = x.set_axis(["t", "o", "h", "l", "c", "v", "ct", "qv", "n", "tbv", "tbq", "ig"][:x.shape[1]], axis=1).astype(float); out.append(x)
    x = pd.concat(out).drop_duplicates("t").sort_values("t"); t = x["t"].to_numpy(); x["t"] = np.where(t > 1e14, t // 1_000_000, t // 1000).astype("int64"); print(kind, sym, "days", n, "rows", len(x)); return x.assign(sym=sym)


K = [x for x in (bars(a + "USDT") for a in CO + EQ) if x is not None]; pd.concat(K)[["sym", "t", "o", "h", "l", "c", "qv", "n", "tbq"]].astype({k: "float32" for k in ("qv", "n", "tbq")}).to_parquet("pub/um1m.parquet", index=False, compression="zstd")
P = [x for x in (bars(a + "USDT", "premiumIndexKlines") for a in CO) if x is not None]
if P: pd.concat(P)[["sym", "t", "o", "h", "l", "c"]].to_parquet("pub/premium.parquet", index=False, compression="zstd")
M = []
for a in CO:
    q = [x for x in many(lambda d: table(f"{V}/futures/um/daily/metrics/{a}USDT/{a}USDT-metrics-{d}.zip"), D) if x is not None]; print("metrics", a, len(q), q[0].columns.tolist() if q else ""); M += [x.assign(sym=a) for x in q]
if M: pd.concat(M).to_parquet("pub/metrics.parquet", index=False, compression="zstd")
S = []
for a in CO:
    q = [x for x in many(lambda d: table(f"{V}/futures/um/daily/bookDepth/{a}USDT/{a}USDT-bookDepth-{d}.zip"), D) if x is not None]; print("bookDepth", a, len(q), q[0].head(12).to_string() if q and a == "BTC" else ""); S += [x.assign(sym=a) for x in q]
if S:
    x = pd.concat(S); x["t"] = (pd.to_datetime(x["timestamp"]).astype("int64") // 10**9).astype("int64") if pd.to_datetime(x["timestamp"].iloc[0]).year > 2000 else x["timestamp"]; x["m"] = x["t"] // 60 * 60; y = x.pivot_table(index=["sym", "m"], columns="percentage", values="notional", aggfunc="last"); y.columns = [f"p{c}" for c in y.columns]; y.astype("float32").reset_index().to_parquet("pub/depth.parquet", index=False, compression="zstd")
for s in ("BTCBVOLUSDT", "ETHBVOLUSDT"):
    q = [x for x in many(lambda d: table(f"{V}/option/daily/BVOLIndex/{s}/{s}-BVOLIndex-{d}.zip"), D) if x is not None]; print(s, len(q), q[0].head(2).to_string() if q else "")
    if q: x = pd.concat(q); x.iloc[::30].to_parquet(f"pub/{s}.parquet", index=False, compression="zstd")
for kind in ("liquidationSnapshot", "bookTicker"):
    for d in ("2026-12-15", "2025-12-15", "2024-03-15"): u = f"{V}/futures/um/daily/{kind}/XRPUSDT/XRPUSDT-{kind}-{d}.zip"; r = None if kind == "bookTicker" and d == "2024-03-15" else L.fetch(u, tries=1); print(kind, d, None if r is None else len(r))
print("done")
