"""Does it help to give recent months more weight in training? Walk-forward test before December (train up to each test
period, then score that period). Built on: second version: thin assets (the ones with a 1-minute series in the scorer's data: equity-type and HYPE) are settled at the
median of five closes around each end, so the target is that return; variance-ratio features; predictions on a 5-minute grid.
Final density models for one pot. Choices (event features, option-implied volatility, number of rounds, score booster,
scale and shape) are made on data before December 2026 only; December is scored once with the chosen model and written out
as forecasts for the official replay. Inputs stop three minutes before the scored start (last=3), as the live service does."""
import io, json, os, sys, time
import numpy as np, pandas as pd, lightgbm as lgb, pyarrow.parquet as pq
from scipy import stats, optimize
sys.path[:0] = ["synth/lab"]
import clib as L, elib as E, events as EV
POT = os.environ["POT"]; HS = [5, 15, 30, 60] if POT == "1h" else [5, 30, 180, 1440]; EQ = POT == "24h_eq"; LAST = int(os.environ.get("LAST", "3"))
ts = lambda s: int(pd.Timestamp(s, tz="UTC").timestamp()); nu_of = lambda x: 2.05 + np.exp(x)
A24 = ["BTC", "ETH", "SOL", "XRP", "HYPE", "XAU", "SP500", "NVDAX", "GOOGLX", "TSLAX", "AAPLX", "WTIOIL", "SPCX"]
CR = A24[:5]; END = ts("2026-12-21")
MAIN = {"XAU": ("XAU", "2025-12", 2), "SP500": ("SPY", "2026-04", 1), "NVDAX": ("NVDA", "2026-03", 0), "GOOGLX": ("GOOGL", "2026-03", 0),
        "TSLAX": ("TSLA", "2026-01", 0), "AAPLX": ("AAPL", "2026-04", 0), "WTIOIL": ("CL", "2026-04", 3), "SPCX": ("SPCX", "2026-05", 0)}
EXTRA = {"AMZN": ("AMZN", "2026-02", 0), "META": ("META", "2026-03", 0), "MSFT": ("MSFT", "2026-04", 0), "COIN": ("COIN", "2026-02", 0), "HOOD": ("HOOD", "2026-02", 0),
         "INTC": ("INTC", "2026-02", 0), "MSTR": ("MSTR", "2026-02", 0), "QQQ": ("QQQ", "2026-04", 1), "XAG": ("XAG", "2026-01", 2), "BZ": ("BZ", "2026-04", 3)}
V0, V1, V2 = (ts("2026-09-01"), ts("2026-10-01"), ts("2026-12-01")) if EQ else (ts("2026-01-01"), ts("2026-06-01"), ts("2026-12-01"))
off = lambda a: 0 if POT == "1h" or a not in A24 else 60 * (A24.index(a) % 5)
sec = lambda x: np.where(x.astype("int64") > 1e11, x.astype("int64") // 1000, x.astype("int64"))
rq = lambda rel: (lambda r: None if r is None else pq.read_table(io.BytesIO(r)).to_pandas())(L.fetch(L.B + rel))


def dvol(ccy):
    f = f"{L.DIR}/dvol_{ccy}.parquet"
    if os.path.exists(f): return pd.read_parquet(f)
    out, a = [], ts("2023-01-01")
    while a < END + 86400:
        b = a + 900 * 3600; j = json.loads(L.fetch(f"https://www.deribit.com/api/v2/public/get_volatility_index_data?currency={ccy}&start_timestamp={a*1000}&end_timestamp={b*1000}&resolution=3600"))
        out += [(int(r[0]) // 1000, float(r[4])) for r in j["result"]["data"]]; a = b
    d = pd.DataFrame(out, columns=["t", "v"]).drop_duplicates("t").sort_values("t"); d.to_parquet(f, index=False); return d


THIN = {"HYPE", *A24[5:], *EXTRA}


def settle_target(b, T, h, x):
    """return between the medians of five closes centred on both ends, and the matching weighted realised variance"""
    if not hasattr(b, "lcm"):
        b.lcm = pd.Series(b.lc).rolling(5, center=True).median().to_numpy()
    M = b.idx(T); ok = (M - 2 >= 0) & (M + h + 2 < b.n); m = np.where(ok, M, 2); m = np.minimum(m, b.n - h - 4)
    x["_ret"] = np.where(ok, b.lcm[m + h] - b.lcm[m], np.nan); r2 = b.r ** 2; tot = (b.c_r2[m + h - 1] - b.c_r2[m + 3])
    for j, w in enumerate((.2, .4, .6, .8)): tot = tot + w * w * (r2[m - 1 + j] + r2[np.minimum(m + h + 2 - j, b.n - 1)])
    x["_rvT"] = np.where(ok, L.lg(tot / h), np.nan)


def vr_features(b, T, x):
    """variance of 5- and 30-minute returns (also of five-minute medians) against the 1-minute variance: noise or trend"""
    if not hasattr(b, "c5"):
        cs = lambda v: np.concatenate([[0.0], np.cumsum(np.nan_to_num(v))]); d = lambda y, k: np.concatenate([np.zeros(k), y[k:] - y[:-k]]) ** 2
        if not hasattr(b, "lcm"): b.lcm = pd.Series(b.lc).rolling(5, center=True).median().to_numpy()
        b.c5 = cs(d(b.lc, 5) / 5); b.c30 = cs(d(b.lc, 30) / 30); b.cm = cs(d(pd.Series(b.lcm).bfill().ffill().to_numpy(), 5) / 3.4)
    e = b.idx(T) - LAST
    for n, c, ks, sh in (("5", b.c5, (30, 60, 240, 1440, 7200), 0), ("30", b.c30, (240, 1440, 7200), 0), ("m", b.cm, (30, 60, 240, 1440, 7200), 2)):
        for k in ks: x[f"vr{n}_{k}"] = np.clip(L.lg(b.win(c, e - sh - k + 1, e - sh)) - L.lg(b.win(b.c_r2, e - k + 1, e)), -4, 3)


def build(a, b, p, T, h, cls, i):
    if EQ:
        x = E.features(b, p, T, h, cls, last=LAST)
    else:
        x = L.features(b, T, h, btc=None if a == "BTC" else BARS["BTC"], last=LAST); x["asset"] = i
        for ccy in ("BTC", "ETH"):                       # hourly closes: the last COMPLETE hour before the forecast
            d = DV[ccy]; k = np.searchsorted(d["t"].to_numpy(), np.asarray(T) - 3600 - 60 * LAST, side="right") - 1; k = np.maximum(k, 0)
            lv = 2 * np.log(d["v"].to_numpy()[k] / 100) - np.log(365 * 1440); x[f"iv_{ccy}"] = lv - x["_base"]; x[f"iv_{ccy}_ch"] = lv - (2 * np.log(d["v"].to_numpy()[np.maximum(k - 24, 0)] / 100) - np.log(365 * 1440))
    vr_features(b, T, x)
    if a in THIN: settle_target(b, T, h, x)
    return pd.concat([x, EV.features(T, h)], axis=1)


t0 = time.time(); BARS, PROF, RAW = {}, {}, {}
if EQ:
    for a, (s, m, _) in {**MAIN, **EXTRA}.items(): RAW[a] = L.load(s, m0=m, market="um"); BARS[a] = L.Bars(RAW[a]); PROF[a] = E.Profile(BARS[a])
else:
    for a in CR[:4]: BARS[a] = L.Bars(L.load(a))
    BARS["HYPE"] = L.Bars(L.load("HYPE", m0="2025-06", market="um")); DV = {c: dvol(c) for c in ("BTC", "ETH")}
ASSETS = list({**MAIN, **EXTRA}) if EQ else CR; cls = lambda a: {**MAIN, **EXTRA}[a][2] if EQ else 0; warm = (15 if EQ else 45) * 86400; step = 900 if POT == "1h" else 1800
P = dict(objective="regression", learning_rate=.03 if EQ else .04, num_leaves=15 if EQ else 31, min_data_in_leaf=600 if EQ else 400, feature_fraction=.5, bagging_fraction=.6 if EQ else .7, bagging_freq=1, lambda_l2=50 if EQ else 20, verbose=-1, num_threads=4)


def cal(r, ls):
    f = lambda p: -np.mean(stats.t.logpdf(r / (np.exp(ls + p[0]) * np.sqrt((nu_of(p[1]) - 2) / nu_of(p[1]))), nu_of(p[1])) - ls - p[0] - .5 * np.log((nu_of(p[1]) - 2) / nu_of(p[1])))
    return optimize.minimize(f, [0.1, 1.0], method="Nelder-Mead").x


def logp(r, ls, c, sref):
    nu = nu_of(c[1]); sc = np.exp(ls + c[0]) * np.sqrt((nu - 2) / nu); k = np.clip(np.floor((r / sref + 6) / .4), -1, 30)
    lo = np.where(k < 0, -np.inf, -6 + .4 * k); hi = np.where(k >= 30, np.inf, -6 + .4 * (k + 1)); return np.log(L.kt(np.maximum(stats.t.cdf(hi * sref / sc, nu) - stats.t.cdf(lo * sref / sc, nu), 0)))



META = json.loads(L.fetch(f"https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent/lab2-{POT}/meta.json"))
import re
def rounds_of(h):
    out = []
    for i in range(3): out.append(L.fetch(f"https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent/lab2-{POT}/h{h}_{i}.txt").decode().count("\nTree="))
    return int(np.mean(out))
FOLDS = [("2026-06-01", "2026-08-01"), ("2026-08-01", "2026-10-01"), ("2026-10-01", "2026-12-01")] if not EQ else [("2026-09-01", "2026-10-01"), ("2026-10-01", "2026-11-01"), ("2026-11-01", "2026-12-01")]
TAUS = [None, 540, 270, 120] if not EQ else [None, 150, 75]
SAVE = []
for h in HS:
    X = []
    for i, a in enumerate(ASSETS):
        b = BARS[a]; st = 600 if EQ and h <= 30 else step; T = np.arange(((b.t0 + warm) // st + 1) * st + off(a), min(b.t0 + 60 * (b.n - 1), V2 - 60 * h), st)
        x = build(a, b, PROF.get(a), T, h, cls(a), i); x["_main"] = (a in MAIN) if EQ else True; x["_i"] = i; X.append(x)
    X = pd.concat(X, ignore_index=True); y = (X["_rvT"] - X["_base"]).to_numpy(); r = X["_ret"].to_numpy(); t = X["_T"].to_numpy(); base = X["_base"].to_numpy(); mn = X["_main"].to_numpy(bool); w0 = np.where(mn, 1., .5)
    g = np.isfinite(y) & np.isfinite(r) & np.isfinite(X["dev2880" if EQ else "rv40320"].to_numpy()); emb = 60 * h + (7200 if EQ else 86400); sref = np.exp(.5 * base) * np.sqrt(h); fe = META[str(h)]["fe"]; nr = rounds_of(h); res = {}
    for f0, f1 in FOLDS:
        TR, CA, TE = g & (t < ts(f0) - 45 * 86400 - emb), g & mn & (t >= ts(f0) - 45 * 86400) & (t < ts(f0) - emb), g & mn & (t >= ts(f0)) & (t < ts(f1) - 60 * h); AL = g & (t < ts(f0) - emb)
        for tau in TAUS:
            wt = lambda q: w0[q] * (1. if tau is None else np.exp(-(ts(f0) - t[q]) / 86400 / tau)); n = nr if tau is None else max(60, int(nr * .8)); sc = lambda q: q.sum() / wt(q).sum() if tau else 1.
            m = lgb.train({**P, "seed": 1}, lgb.Dataset(X.loc[TR, fe], y[TR], weight=wt(TR) * sc(TR)), n); c = cal(r[CA], .5 * (base[CA] + m.predict(X.loc[CA, fe]) + np.log(h)))       # calibration from a model that has not seen those 45 days
            m = lgb.train({**P, "seed": 1}, lgb.Dataset(X.loc[AL, fe], y[AL], weight=wt(AL) * sc(AL)), n); l_ = .5 * (base[TE] + m.predict(X.loc[TE, fe]) + np.log(h)); v = logp(r[TE], l_, c, sref[TE]); res.setdefault(tau, []).append((v, t[TE] // 86400)); SAVE.append(pd.DataFrame({"i": X["_i"].to_numpy()[TE], "T": t[TE], "h": h, "tau": -1 if tau is None else tau, "ls": (l_ + c[0]).astype("float32"), "ret": r[TE].astype("float32"), "nu": np.float32(nu_of(c[1]))}))
    b0 = np.concatenate([q[0] for q in res[None]]); dd = np.concatenate([q[1] for q in res[None]])
    for tau in TAUS[1:]:
        v = np.concatenate([q[0] for q in res[tau]]) - b0; d = pd.Series(v).groupby(dd).mean(); print(f"  h{h} recency {tau:4d} days: x1000 {v.mean()*1000:+.2f} (t {d.mean()/d.std()*np.sqrt(len(d)):+.1f}); by period " + " ".join(f"{(a_[0]-b_[0]).mean()*1000:+.2f}" for a_, b_ in zip(res[tau], res[None])) + f"  {time.time()-t0:.0f}s", flush=True)
os.makedirs(f"labdata/m_{POT}", exist_ok=True); pd.concat(SAVE, ignore_index=True).to_parquet(f"labdata/m_{POT}/recency.parquet", index=False); json.dump(ASSETS, open(f"labdata/m_{POT}/assets.json", "w")); print("done")
