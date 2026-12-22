"""Out-of-fold expected sizes for the whole history: every month (or five months for crypto) is forecast by trees that never saw
it, with the inputs, rounds and second stage of the deployed version. The errors show where size or tail shape depend on the
state of the market. Public prices only; nothing after November 2026."""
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


def vr_features(b, T, x, last=None):
    """variance of 5- and 30-minute returns (also of five-minute medians) against the 1-minute variance: noise or trend"""
    if not hasattr(b, "c5"):
        cs = lambda v: np.concatenate([[0.0], np.cumsum(np.nan_to_num(v))]); d = lambda y, k: np.concatenate([np.zeros(k), y[k:] - y[:-k]]) ** 2
        if not hasattr(b, "lcm"): b.lcm = pd.Series(b.lc).rolling(5, center=True).median().to_numpy()
        b.c5 = cs(d(b.lc, 5) / 5); b.c30 = cs(d(b.lc, 30) / 30); b.cm = cs(d(pd.Series(b.lcm).bfill().ffill().to_numpy(), 5) / 3.4)
    e = b.idx(T) - (last or LAST)
    for n, c, ks, sh in (("5", b.c5, (30, 60, 240, 1440, 7200), 0), ("30", b.c30, (240, 1440, 7200), 0), ("m", b.cm, (30, 60, 240, 1440, 7200), 2)):
        for k in ks: x[f"vr{n}_{k}"] = np.clip(L.lg(b.win(c, e - sh - k + 1, e - sh)) - L.lg(b.win(b.c_r2, e - k + 1, e)), -4, 3)


def build(a, b, p, T, h, cls, i, last=None):
    last = last or LAST
    if EQ:
        x = E.features(b, p, T, h, cls, last=last)
    else:
        x = L.features(b, T, h, btc=None if a == "BTC" else BARS["BTC"], last=last); x["asset"] = i
        for ccy in ("BTC", "ETH"):                       # hourly closes: the last COMPLETE hour before the forecast
            d = DV[ccy]; k = np.searchsorted(d["t"].to_numpy(), np.asarray(T) - 3600 - 60 * last, side="right") - 1; k = np.maximum(k, 0)
            lv = 2 * np.log(d["v"].to_numpy()[k] / 100) - np.log(365 * 1440); x[f"iv_{ccy}"] = lv - x["_base"]; x[f"iv_{ccy}_ch"] = lv - (2 * np.log(d["v"].to_numpy()[np.maximum(k - 24, 0)] / 100) - np.log(365 * 1440))
    vr_features(b, T, x, last)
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
def rounds_of(h):
    return int(np.mean([L.fetch(f"https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent/lab2-{POT}/h{h}_{i}.txt").decode().count("\nTree=") for i in range(3)]))



HS = [int(q) for q in os.environ.get("ACC_H", ",".join(map(str, HS))).split(",")]; os.makedirs("pub", exist_ok=True)
nb_of = lambda h: (lambda r: r.decode().count("\nTree=") if r else 0)(L.fetch(f"https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent/lab2-{POT}/h{h}_b.txt"))


def boost(X, fe, tr, l0, c, r, w, rounds):
    """second stage of the deployed version: trees on the likelihood of the scored return itself"""
    nu = nu_of(c[1]); sc = np.exp(l0 + c[0]) * np.sqrt((nu - 2) / nu)
    def obj(q, d): u = d.r2 * np.exp(-2 * q); u = u / (1 + u); return (1 - (nu + 1) * u) * d.w, np.maximum(2 * (nu + 1) * u * (1 - u), .3) * d.w
    a1 = lgb.Dataset(X.loc[tr, fe], np.zeros(tr.sum())); a1.r2 = r[tr] ** 2 / nu / sc ** 2; a1.w = w[tr]
    return lgb.train({**P, "objective": obj, "learning_rate": .02, "num_leaves": 15 if not EQ else 7, "min_data_in_leaf": 2000}, a1, rounds)


for h in HS:
    X = []
    for i, a in enumerate(ASSETS):
        b = BARS[a]; st = 600 if EQ and h <= 30 else step; T = np.arange(((b.t0 + warm) // st + 1) * st + off(a), min(b.t0 + 60 * (b.n - 1), V2 - 60 * h), st)
        x = build(a, b, PROF.get(a), T, h, cls(a), i); x["_main"] = (a in MAIN) if EQ else True; x["_i"] = i; X.append(x)
    X = pd.concat(X, ignore_index=True); y = (X["_rvT"] - X["_base"]).to_numpy(); r = X["_ret"].to_numpy(); t = X["_T"].to_numpy(); base = X["_base"].to_numpy(); mn = X["_main"].to_numpy(bool); w0 = np.where(mn, 1., .5)
    g = np.isfinite(y) & np.isfinite(r) & np.isfinite(X["dev2880" if EQ else "rv40320"].to_numpy()); emb = 60 * h + (7200 if EQ else 86400); fe = META[str(h)]["fe"]; nr, nb = rounds_of(h), nb_of(h); nu0 = META[str(h)]["nu"]
    mon = pd.to_datetime(t, unit="s").to_period("M"); k = (mon.year * 12 + mon.month).to_numpy(); k = k - k.min(); size = 1 if EQ else 5; fold = k // size; ls = np.full(len(X), np.nan)
    for f in np.unique(fold[g]):
        te = g & (fold == f); a0, a1 = t[te].min(), t[te].max(); tr = g & ((t < a0 - emb) | (t > a1 + emb))
        if tr.sum() < 50000 / (1 if h < 100 else 3) or te.sum() < 100: continue
        m = lgb.train({**P, "seed": 1}, lgb.Dataset(X.loc[tr, fe], y[tr], weight=w0[tr]), nr); l0 = .5 * (base + m.predict(X[fe]) + np.log(h)); c = cal(r[tr & mn], l0[tr & mn])
        mb = boost(X, fe, tr, l0[tr], c, r, w0, nb) if nb else None; ls[te] = l0[te] + (mb.predict(X.loc[te, fe]) if nb else 0) + c[0]; z = r[te & mn] / np.exp(ls[te & mn]); print(f"  h{h} fold {f} {str(pd.Timestamp(a0, unit='s'))[:10]}..{str(pd.Timestamp(a1, unit='s'))[:10]} train {tr.sum()} test {te.sum()} nu {nu_of(c[1]):.2f} rms z {np.sqrt(np.mean(np.minimum(z*z, 36))):.3f} {time.time()-t0:.0f}s", flush=True)
    q = g & np.isfinite(ls); keep = [c_ for c_ in (["dev5", "dev15", "dev60", "dev240", "dev1440", "dev7200", "jmp60", "jmp1440", "lv", "zero60", "grp", "hh", "w_cash", "w_clo", "w_eve", "ny_dow", "aret60", "aret1440"] if EQ else ["rv5", "rv15", "rv60", "rv240", "rv2880", "rv10080", "pk5", "pk60", "jmp15", "jmp60", "jmp1440", "sT_d20", "sT_w8", "vo5", "vo60", "aret5", "aret60", "aret1440", "utc_min", "ny_min", "dow", "d830_in", "fed_in"]) if c_ in X]
    O = X.loc[q, ["_i", "_T", "_base", "_ret", *keep]].copy(); O["ls"] = ls[q]; O["fold"] = fold[q]; O = O.astype({c_: "float32" for c_ in O.columns if c_ not in ("_i", "_T", "fold")}); O["_i"] = O["_i"].astype("int8"); O["fold"] = O["fold"].astype("int8"); O.to_parquet(f"pub/x_{POT}_{h}.parquet", index=False, compression="zstd"); print(f"  h{h} saved {len(O)} rows, {os.path.getsize(f'pub/x_{POT}_{h}.parquet')//1000000} MB", flush=True)
json.dump(ASSETS, open("pub/assets.json", "w")); print("done")
