"""Minute-level realised measures from Binance 1-second klines (public dumps): finer look at the current volatility."""
import concurrent.futures as cf, io, os, sys, zipfile
import numpy as np, pandas as pd
sys.path.insert(0, "synth/lab")
import clib as L


def one(job):
    a, kind, key = job
    u = f"{L.V}/spot/{kind}/klines/{a}USDT/1s/{a}USDT-1s-{key}.zip"
    raw = L.fetch(u)
    if raw is None:
        return None
    z = zipfile.ZipFile(io.BytesIO(raw))
    d = pd.read_csv(z.open(z.namelist()[0]), header=None, usecols=[0, 4, 8], names=["t", "c", "n"], engine="c", low_memory=False)
    if not str(d["t"].iloc[0]).isdigit():
        d = d.iloc[1:].astype(float)
    t = d["t"].to_numpy(float); t = np.where(t > 1e14, t / 1e6, t / 1e3).astype("int64")
    t0 = t[0] // 60 * 60; n = (t[-1] - t0) // 60 * 60 + 60
    c = np.full(n, np.nan); c[t - t0] = np.log(d["c"].to_numpy(float)); tr = np.zeros(n); tr[t - t0] = d["n"].to_numpy(float)
    c = pd.Series(c).ffill().bfill().to_numpy()
    r1 = np.diff(c, prepend=c[0]); out = {"t": t0 + 60 * np.arange(n // 60)}
    out["s1"] = (r1 ** 2).reshape(-1, 60).sum(1)
    for k in (5, 15):
        ck = c[k - 1::k]; rk = np.diff(ck, prepend=ck[0]); out[f"s{k}"] = (rk ** 2).reshape(-1, 60 // k).sum(1)
    out["act"] = (tr > 0).reshape(-1, 60).mean(1); out["mx"] = np.abs(r1).reshape(-1, 60).max(1)
    return pd.DataFrame(out).astype({k: "float32" for k in out if k != "t"})


def load(a, m0="2025-01", last_day="2026-12-21"):
    f = f"{L.DIR}/{a}_sec_{m0}_{last_day}.parquet"
    if os.path.exists(f):
        return pd.read_parquet(f)
    jobs = [(a, "monthly", str(p)) for p in pd.period_range(m0, "2026-11", freq="M")] + \
           [(a, "daily", str(x.date())) for x in pd.date_range("2026-12-01", last_day)]
    with cf.ProcessPoolExecutor(3) as ex:
        parts = [x for x in ex.map(one, jobs) if x is not None]
    d = pd.concat(parts, ignore_index=True).drop_duplicates("t").sort_values("t").reset_index(drop=True)
    d.to_parquet(f, index=False); print("sec", a, len(d), "minutes", pd.Timestamp(d["t"].iloc[0], unit="s"), flush=True)
    return d


def sec_features(d, bars, T, base, last=2):
    """windows ending at candle M-last, relative to the last-day 1-minute variance level `base` (log)"""
    n = bars.n; g = {}
    pos = (d["t"].to_numpy("int64") - bars.t0) // 60; ok = (pos >= 0) & (pos < n)
    e = bars.idx(T) - last
    for c in ("s1", "s5", "s15", "act"):
        x = np.full(n, np.nan); x[pos[ok]] = d[c].to_numpy(float)[ok]
        have = np.concatenate([[0], np.cumsum(np.isfinite(x))]); cum = np.concatenate([[0.0], np.cumsum(np.nan_to_num(x))])
        for k in (1, 2, 5, 10, 15, 30, 60, 240):
            a = e - k + 1; good = (a >= 1) & (e < n); a_, e_ = np.where(good, a, 1), np.where(good, e, 1)
            v = np.where(good & (have[e_ + 1] - have[a_] == k), (cum[e_ + 1] - cum[a_]) / k, np.nan)
            g[f"{c}_{k}"] = v if c == "act" else L.lg(v) - base
    return pd.DataFrame(g)
