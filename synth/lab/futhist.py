"""Public Binance derivatives data, long history in five-minute steps: open interest and account ratios (daily dumps), futures bars
(monthly dumps, condensed), options volatility index (daily dumps, last value of every five minutes). Research data only."""
import concurrent.futures as cf, io, os, sys, time, zipfile
import numpy as np, pandas as pd
sys.path[:0] = ["synth/lab"]
import clib as L
A, B, S = os.environ.get("FROM", "2023-01-01"), os.environ.get("TO", "2026-12-21"), os.environ["SYM"]; V = L.V; os.makedirs("pub", exist_ok=True); t0 = time.time(); D = [str(x.date()) for x in pd.date_range(A, B)]


def table(u):
    r = L.fetch(u, tries=4)
    if r is None: return None
    z = zipfile.ZipFile(io.BytesIO(r)); return pd.read_csv(z.open(z.namelist()[0]), low_memory=False)


def many(f, xs, n=24):
    with cf.ThreadPoolExecutor(n) as ex: return list(ex.map(f, xs))


sec = lambda x: np.where(x > 1e14, x // 1_000_000, np.where(x > 1e11, x // 1000, x)).astype("int64")
if S.endswith("BVOLUSDT"):
    def one(d):
        x = table(f"{V}/option/daily/BVOLIndex/{S}/{S}-BVOLIndex-{d}.zip")
        if x is None: return None
        t = sec(x["calc_time"].astype("int64").to_numpy()); return pd.DataFrame(dict(t=t // 300 * 300, v=x["index_value"].astype(float))).groupby("t").v.last().reset_index()
    q = many(one, D, 12); x = pd.concat([y for y in q if y is not None]); x.astype({"v": "float32"}).to_parquet(f"pub/{S}.parquet", index=False, compression="zstd"); print(S, "days", sum(y is not None for y in q), "of", len(D), len(x), f"{time.time()-t0:.0f}s"); sys.exit(0)
q = many(lambda d: table(f"{V}/futures/um/daily/metrics/{S}/{S}-metrics-{d}.zip"), D); x = pd.concat([y for y in q if y is not None]); print(S, "metrics days", sum(y is not None for y in q), "of", len(D), x.columns.tolist(), f"{time.time()-t0:.0f}s", flush=True)
x["t"] = (pd.to_datetime(x["create_time"]).astype("datetime64[s]").astype("int64")).round(-1).astype("int64") // 300 * 300; C = [c for c in x.columns if c not in ("create_time", "symbol", "t")]; x = x.drop_duplicates("t").sort_values("t")[["t"] + C].astype({c: "float64" if "open_interest" in c else "float32" for c in C}); x.to_parquet(f"pub/{S}_metrics.parquet", index=False, compression="zstd")
M = [str(p) for p in pd.period_range(A[:7], pd.Period(B[:7]) - 1, freq="M")]; U = [f"{V}/futures/um/monthly/klines/{S}/1m/{S}-1m-{m}.zip" for m in M] + [f"{V}/futures/um/daily/klines/{S}/1m/{S}-1m-{d}.zip" for d in D if d[:7] == B[:7]]; o = []
for y in many(table, U, 8):
    if y is None: continue
    if not str(y.columns[0]).startswith("open"): y = pd.concat([pd.DataFrame([y.columns.tolist()], columns=range(y.shape[1])), y.set_axis(range(y.shape[1]), axis=1)])
    y = y.set_axis(["t", "o", "h", "l", "c", "v", "ct", "qv", "n", "tbv", "tbq", "ig"][:y.shape[1]], axis=1).astype(float); y["t"] = sec(y["t"].to_numpy()); o.append(y[["t", "o", "h", "l", "c", "qv", "n", "tbq"]])
y = pd.concat(o).drop_duplicates("t").sort_values("t"); y["lc"] = np.log(y.c); y["r2"] = (y.lc.diff() ** 2).fillna(0); y["pk"] = np.log(y.h / y.l) ** 2 / 2.772589; y["b"] = y.t // 300 * 300; g = y.groupby("b"); z = pd.DataFrame(dict(c=g.c.last(), qv=g.qv.sum(), n=g.n.sum(), tbq=g.tbq.sum(), r2=g.r2.sum(), pk=g.pk.sum())).reset_index().rename(columns={"b": "t"}); z.astype({k: "float32" for k in ("qv", "n", "tbq", "r2", "pk")}).to_parquet(f"pub/{S}_bars.parquet", index=False, compression="zstd"); print(S, "bars", len(z), f"{time.time()-t0:.0f}s done")
