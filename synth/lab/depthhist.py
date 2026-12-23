"""Public Binance futures order-book depth (daily dumps, a snapshot about every 30 s) and premium index, long history in five-minute steps.
Research data only."""
import concurrent.futures as cf, io, os, sys, time, zipfile
import numpy as np, pandas as pd
sys.path[:0] = ["synth/lab"]
import clib as L
A, B, S = os.environ.get("FROM", "2023-01-01"), os.environ.get("TO", "2026-12-22"), os.environ["SYM"]; V = L.V; os.makedirs("pub", exist_ok=True); t0 = time.time(); D = [str(x.date()) for x in pd.date_range(A, B)]
sec = lambda x: np.where(x > 1e14, x // 1_000_000, np.where(x > 1e11, x // 1000, x)).astype("int64")


def table(u):
    r = L.fetch(u, tries=4)
    if r is None: return None
    z = zipfile.ZipFile(io.BytesIO(r)); return pd.read_csv(z.open(z.namelist()[0]), low_memory=False)


def many(f, xs, n=16):
    with cf.ThreadPoolExecutor(n) as ex: return list(ex.map(f, xs))


def dep(d):
    x = table(f"{V}/futures/um/daily/bookDepth/{S}/{S}-bookDepth-{d}.zip")
    if x is None: return None
    t = x["timestamp"]; t = pd.to_datetime(t).astype("datetime64[s]").astype("int64").to_numpy() if t.dtype == object or str(t.dtype).startswith(("str", "datetime")) else sec(t.astype("int64").to_numpy())
    y = pd.DataFrame(dict(b=t // 300 * 300, p=x["percentage"].astype(float).round(1), n=x["notional"].astype(float))); g = y.groupby(["b", "p"]).n.agg(["mean", "last"]).unstack(); g.columns = [f"{a}{b:g}" for a, b in g.columns]; return g.reset_index().rename(columns={"b": "t"})


q = many(dep, D); x = pd.concat([y for y in q if y is not None], ignore_index=True); print(S, "depth days", sum(y is not None for y in q), "of", len(D), x.shape, x.columns.tolist(), f"{time.time()-t0:.0f}s", flush=True); print(x.tail(2).to_string()); x.astype({c: "float32" for c in x if c != "t"}).to_parquet(f"pub/{S}_depth.parquet", index=False, compression="zstd")
M = [str(p) for p in pd.period_range(A[:7], pd.Period(B[:7]) - 1, freq="M")]; U = [f"{V}/futures/um/monthly/premiumIndexKlines/{S}/1m/{S}-1m-{m}.zip" for m in M] + [f"{V}/futures/um/daily/premiumIndexKlines/{S}/1m/{S}-1m-{d}.zip" for d in D if d[:7] == B[:7]]; o = []
for y in many(table, U, 8):
    if y is None: continue
    if not str(y.columns[0]).startswith("open"): y = pd.concat([pd.DataFrame([y.columns.tolist()], columns=range(y.shape[1])), y.set_axis(range(y.shape[1]), axis=1)])
    y = y.iloc[:, :5].set_axis(["t", "o", "h", "l", "c"], axis=1).astype(float); y["t"] = sec(y["t"].to_numpy()); o.append(y)
y = pd.concat(o).drop_duplicates("t").sort_values("t"); y["d2"] = (y.c.diff() ** 2).fillna(0); y["b"] = y.t // 300 * 300; g = y.groupby("b"); z = pd.DataFrame(dict(p=g.c.mean(), hi=g.h.max(), lo=g.l.min(), d2=g.d2.sum())).reset_index().rename(columns={"b": "t"}); z.astype({k: "float32" for k in ("p", "hi", "lo", "d2")}).to_parquet(f"pub/{S}_premium.parquet", index=False, compression="zstd"); print(S, "premium", len(z), f"{time.time()-t0:.0f}s done")
