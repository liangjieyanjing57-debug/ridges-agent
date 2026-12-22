"""Second version: thin assets (the ones with a 1-minute series in the scorer's data: equity-type and HYPE) are settled at the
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


MODEL, FINAL = {}, {}
for h in HS:
    X = []
    for i, a in enumerate(ASSETS):
        b = BARS[a]; st = 600 if EQ and h <= 30 else step; T = np.arange(((b.t0 + warm) // st + 1) * st + off(a), min(b.t0 + 60 * (b.n - 1), V2 - 60 * h), st)
        x = build(a, b, PROF.get(a), T, h, cls(a), i); x["_main"] = (a in MAIN) if EQ else True; X.append(x)
    X = pd.concat(X, ignore_index=True); y = (X["_rvT"] - X["_base"]).to_numpy(); r = X["_ret"].to_numpy(); t = X["_T"].to_numpy(); base = X["_base"].to_numpy(); mn = X["_main"].to_numpy(bool)
    g = np.isfinite(y) & np.isfinite(r) & np.isfinite(X["dev2880" if EQ else "rv40320"].to_numpy()); w = np.where(mn, 1., .5); emb = 60 * h + (7200 if EQ else 86400)
    TR, VA, TE = g & (t < V0 - emb), g & (t >= V0) & (t < V1 - 60 * h), g & (t >= V1) & mn; VM = VA & mn; sref = np.exp(.5 * base) * np.sqrt(h); day = t // 86400
    ivc = [c for c in X.columns if c.startswith("iv_")]; evc = [c for c in X.columns if c.startswith(("d830_", "fed_"))]; vrc = [c for c in X.columns if c.startswith("vr")]; core = [c for c in X.columns if not c.startswith("_") and c not in ivc + evc + vrc]
    ls = lambda p: .5 * (base + p + np.log(h))
    def fit(fe, tr, rounds=None, seed=0, tgt=y):
        ds = lgb.Dataset(X.loc[tr, fe], tgt[tr], weight=w[tr])
        if rounds: return lgb.train({**P, "seed": seed}, ds, rounds)
        return lgb.train({**P, "seed": seed}, ds, 1500, valid_sets=[lgb.Dataset(X.loc[VA, fe], tgt[VA], reference=ds)], callbacks=[lgb.early_stopping(60, verbose=False)])
    def boost(fe, tr, l0, c, rounds=None):
        nu = nu_of(c[1]); sc = np.exp(l0 + c[0]) * np.sqrt((nu - 2) / nu)
        def obj(q, d): u = d.r2 * np.exp(-2 * q); u = u / (1 + u); return (1 - (nu + 1) * u) * d.w, np.maximum(2 * (nu + 1) * u * (1 - u), .3) * d.w
        def fev(q, d): return "nll", float(np.average(q + (nu + 1) / 2 * np.log1p(d.r2 * np.exp(-2 * q)), weights=d.w)), False
        a1 = lgb.Dataset(X.loc[tr, fe], np.zeros(tr.sum())); a1.r2 = r[tr] ** 2 / nu / sc[tr] ** 2; a1.w = w[tr]; q = {**P, "objective": obj, "learning_rate": .02, "num_leaves": 15 if not EQ else 7, "min_data_in_leaf": 2000}
        if rounds is not None: return lgb.train(q, a1, rounds) if rounds else None
        a2 = lgb.Dataset(X.loc[VA, fe], np.zeros(VA.sum()), reference=a1); a2.r2 = r[VA] ** 2 / nu / sc[VA] ** 2; a2.w = w[VA]
        return lgb.train(q, a1, 600, valid_sets=[a2], feval=fev, callbacks=[lgb.early_stopping(50, verbose=False)])
    ref = {}
    def rep(name, l_):
        c = cal(r[VM], l_[VM]); lv, lt = logp(r[VM], l_[VM], c, sref[VM]), logp(r[TE], l_[TE], c, sref[TE]); ref.setdefault("v", lv); ref.setdefault("t", lt)
        d = pd.Series(lt - ref["t"]).groupby(day[TE]).mean(); print(f"  h{h:<5d}{name:22s} valid {lv.mean():+.4f} ({np.mean(lv-ref['v']):+.4f})  test {lt.mean():+.4f} ({np.mean(lt-ref['t']):+.4f}, t {d.mean()/(d.std()+1e-12)*np.sqrt(len(d)):+.1f})  a {c[0]:+.3f} nu {nu_of(c[1]):.2f}", flush=True); return np.mean(lv - ref["v"]), c
    m0 = fit(core, TR); _, _ = rep("core", ls(m0.predict(X[core]))); fe, best = core, 0.0
    for nme, add in [("variance ratios", vrc), ("events", evc)] + ([("implied vol", ivc)] if ivc else []):
        m = fit(fe + add, TR); gain, _ = rep(f"+{nme}", ls(m.predict(X[fe + add])))
        if gain > best + 0.0003: fe, best, m0 = fe + add, gain, m
    ms = [m0] + [fit(fe, TR, seed=s) for s in (1, 2)]; pe = np.mean([m.predict(X[fe]) for m in ms], 0); gain, c = rep("avg of 3", ls(pe))
    mb = boost(fe, TR, ls(pe), cal(r[TR], ls(pe)[TR])); nb = mb.best_iteration; l1 = ls(pe) + mb.predict(X[fe], num_iteration=nb); g1, c1 = rep(f"+score booster({nb})", l1)
    use = g1 > gain; nr = [max(20, int(m.best_iteration * 1.1)) for m in ms]
    # refit on everything before December with the fixed choices
    AL = g & (t < V2 - emb); fm = [fit(fe, AL, rounds=n, seed=s) for s, n in enumerate(nr)]; pa = np.mean([m.predict(X[fe]) for m in fm], 0); fb = boost(fe, AL, ls(pa), cal(r[AL], ls(pa)[AL]), rounds=nb) if use and nb else None
    FINAL[h] = dict(fe=fe, ms=fm, mb=fb, c=(c1 if use else c)); print(f"  h{h}: features {'core' if fe == core else [x for x in fe if x not in core]}, booster {use}, trees {nr}+{nb if use else 0}, {time.time()-t0:.0f}s", flush=True)
    os.makedirs(f"labdata/m_{POT}", exist_ok=True); [m.save_model(f"labdata/m_{POT}/h{h}_{i}.txt") for i, m in enumerate(fm)]; fb is not None and fb.save_model(f"labdata/m_{POT}/h{h}_b.txt")
json.dump({str(h): dict(fe=v["fe"], n=len(v["ms"]), booster=v["mb"] is not None, a=float(v["c"][0]), nu=float(nu_of(v["c"][1]))) for h, v in FINAL.items()}, open(f"labdata/m_{POT}/meta.json", "w"))


def predict(x, h):
    f = FINAL[h]; x = x.reindex(columns=list(dict.fromkeys(list(x.columns) + f["fe"]))).astype(float, errors="ignore"); p = np.mean([m.predict(x[f["fe"]]) for m in f["ms"]], 0); return .5 * (x["_base"].to_numpy() + p + np.log(h)) + (f["mb"].predict(x[f["fe"]]) if f["mb"] else 0) + f["c"][0]


# ---- predictions on a 5-minute grid since 2026-11-24 (models know nothing after November); equity-type inputs are the scorer's own closes
names = list(MAIN) if EQ else CR; px = rq("bx_pot_credit/px1m.parquet"); px["t"] = sec(px["minute_ts"]); out = []
for i, a in enumerate(names):
    b, p = BARS[a], PROF.get(a)
    if EQ or (a == "HYPE" and os.environ.get("HYPE_HL")):
        q = px[px["asset"] == a].drop_duplicates("t").sort_values("t"); u = RAW[a] if EQ else None
        u = u[u["t"] < int(q["t"].iloc[0])]
        s_ = pd.Series(np.concatenate([u["close"].to_numpy(float) * float(q["close"].iloc[0]) / float(u["close"].iloc[-1]), q["close"].to_numpy(float)]), np.concatenate([u["t"].to_numpy(), q["t"].to_numpy()]))
        s_ = s_.reindex(np.arange(s_.index[0], s_.index[-1] + 60, 60)).ffill(); d = pd.DataFrame({"t": s_.index, "close": s_.to_numpy()}); d["high"] = d["low"] = d["close"]; d["trades"] = d["volume"] = d["tbv"] = 0.0; b = L.Bars(d); p = E.Profile(b)
    T = np.arange(ts("2026-11-24"), b.t0 + 60 * (b.n - 1), 300) + off(a)
    for h in HS:
        x = build(a, b, p, T, h, cls(a), i); out.append(pd.DataFrame({"asset": a, "T": T, "h": h, "ls": predict(x, h), "base": x["_base"], "ret": x["_ret"]}))
G = pd.concat(out, ignore_index=True).astype({"ls": "float32", "base": "float32", "ret": "float32"}); G.to_parquet(f"labdata/m_{POT}/grid.parquet", index=False); px[["asset", "t", "close"]].to_parquet(f"labdata/m_{POT}/px1m.parquet", index=False)
z = (G["ret"] / np.exp(G["ls"])).to_numpy(); print(G.assign(z2=z ** 2, az=np.abs(z)).groupby(["h", "asset"])[["z2", "az"]].mean().round(3).unstack().to_string()); print("grid rows", len(G), f"{time.time()-t0:.0f}s\ndone")
