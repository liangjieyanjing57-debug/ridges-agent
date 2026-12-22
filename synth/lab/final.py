"""Final density models for one pot. Choices (event features, option-implied volatility, number of rounds, score booster,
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


def build(a, b, p, T, h, cls, i):
    if EQ:
        x = E.features(b, p, T, h, cls, last=LAST)
    else:
        x = L.features(b, T, h, btc=None if a == "BTC" else BARS["BTC"], last=LAST); x["asset"] = i
        for ccy in ("BTC", "ETH"):                       # hourly closes: the last COMPLETE hour before the forecast
            d = DV[ccy]; k = np.searchsorted(d["t"].to_numpy(), np.asarray(T) - 3600 - 60 * LAST, side="right") - 1; k = np.maximum(k, 0)
            lv = 2 * np.log(d["v"].to_numpy()[k] / 100) - np.log(365 * 1440); x[f"iv_{ccy}"] = lv - x["_base"]; x[f"iv_{ccy}_ch"] = lv - (2 * np.log(d["v"].to_numpy()[np.maximum(k - 24, 0)] / 100) - np.log(365 * 1440))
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
        b = BARS[a]; T = np.arange(((b.t0 + warm) // step + 1) * step + off(a), min(b.t0 + 60 * (b.n - 1), V2 - 60 * h), step)
        x = build(a, b, PROF.get(a), T, h, cls(a), i); x["_main"] = (a in MAIN) if EQ else True; X.append(x)
    X = pd.concat(X, ignore_index=True); y = (X["_rvT"] - X["_base"]).to_numpy(); r = X["_ret"].to_numpy(); t = X["_T"].to_numpy(); base = X["_base"].to_numpy(); mn = X["_main"].to_numpy(bool)
    g = np.isfinite(y) & np.isfinite(r) & np.isfinite(X["dev2880" if EQ else "rv40320"].to_numpy()); w = np.where(mn, 1., .5); emb = 60 * h + (7200 if EQ else 86400)
    TR, VA, TE = g & (t < V0 - emb), g & (t >= V0) & (t < V1 - 60 * h), g & (t >= V1) & mn; VM = VA & mn; sref = np.exp(.5 * base) * np.sqrt(h); day = t // 86400
    ivc = [c for c in X.columns if c.startswith("iv_")]; evc = [c for c in X.columns if c.startswith(("d830_", "fed_"))]; core = [c for c in X.columns if not c.startswith("_") and c not in ivc + evc]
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
    for nme, add in [("events", evc)] + ([("implied vol", ivc)] if ivc else []):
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


# ---- December, once: inputs for the equity-type assets come from the scorer's own Hyperliquid closes
names = list(MAIN) if EQ else CR; TT = {a: np.arange(V2, END, 900 if POT == "1h" else 3600) + off(a) for a in names}; LS = {}
if EQ:
    px = rq("bx_pot_credit/px1m.parquet"); px["t"] = sec(px["minute_ts"])
for i, a in enumerate(names):
    b, p = BARS[a], PROF.get(a)
    if EQ:
        q = px[px["asset"] == a].drop_duplicates("t").sort_values("t"); u = RAW[a]; u = u[u["t"] < int(q["t"].iloc[0])]
        s = pd.Series(np.concatenate([u["close"].to_numpy(float) * float(q["close"].iloc[0]) / float(u["close"].iloc[-1]), q["close"].to_numpy(float)]), np.concatenate([u["t"].to_numpy(), q["t"].to_numpy()]))
        s = s.reindex(np.arange(s.index[0], s.index[-1] + 60, 60)).ffill(); d = pd.DataFrame({"t": s.index, "close": s.to_numpy()}); d["high"] = d["low"] = d["close"]; d["trades"] = d["volume"] = d["tbv"] = 0.0; b = L.Bars(d); p = E.Profile(b)
    for h in HS: LS[(a, h)] = dict(zip(TT[a].tolist(), predict(build(a, b, p, TT[a], h, cls(a), i), h)))
comp = "1h" if POT == "1h" else "24h"; keys, mine, fc = [], [], []; grid = (np.arange(1000) + .5) / 1000
for dd in pd.date_range("2026-12-01", "2026-12-20"):
    c = rq(f"bx_pot_credit/binned/competition={comp}/date={dd:%Y-%m-%d}/counts.parquet")
    if c is None: print("no counts", dd.date()); continue
    c = c[c["asset"].isin(names)].copy(); c["T"] = sec(c["start_time"]); c = c[[T in LS[(a, HS[0])] for a, T in zip(c["asset"], c["T"])]]; fr = []
    for k in range(27 if comp == "1h" else 51):
        u = dd + pd.Timedelta(hours=k); q = rq(f"prices/date={u:%Y-%m-%d}/hour={u:%H}/prices.parquet")
        if q is not None: fr.append(q[q["asset"].isin(names)][["asset", "grid_ts", "price"]])
    q = pd.concat(fr); q["G"] = sec(q["grid_ts"]); q = q.drop_duplicates(["asset", "G"]).set_index(["asset", "G"])["price"].astype(float).to_dict()
    for (a, T), gg in c.groupby(["asset", "T"]):
        s1 = float(gg["sigma"].iloc[0]); p0 = q.get((a, T)); cnt = []
        for h in HS:
            l_, nu, s = LS[(a, h)][T], nu_of(FINAL[h]["c"][1]), s1 * np.sqrt(h / 60)
            if not np.isfinite(l_): cnt = None; break
            z = stats.t.ppf(grid, nu) * np.exp(l_) * np.sqrt((nu - 2) / nu) / s; cn = np.bincount(np.searchsorted(L.EDGES, z, side="right"), minlength=32); cnt.append(cn); p1 = q.get((a, T + 60 * h))
            if p0 is None or p1 is None: continue
            k = int(np.searchsorted(L.EDGES, np.log(p1 / p0) / s, side="right")); qk = (gg[f"h{h}_b{k:02d}"].to_numpy(float) + .5) / (gg["n"].to_numpy(float) + 16); mx = qk.mean(); pm = (cn[k] + .5) / 1016
            keys.append(pd.DataFrame({"uid": gg["uid"].to_numpy(), "T": T, "h": h, "rel": np.log(qk / mx), "val": np.log(.95 + .05 * qk / mx)})); mine.append((a, T, h, np.log(pm / mx), np.log(.95 + .05 * pm / mx)))
        if cnt is not None: fc.append((a, int(T), np.stack(cnt).astype("uint16").tobytes()))
K = pd.concat(keys, ignore_index=True); Q = pd.DataFrame(mine, columns=["a", "T", "h", "rel", "val"]); n = K.groupby("uid").size(); A = K[K.uid.isin(n[n >= .6 * n.max()].index)].groupby("uid")[["rel", "val"]].mean()
print(f"\nDECEMBER 1-20 {POT} vs {len(A)} published keys, rows {len(Q)} (1000 stratified paths, last={LAST}): rel {Q.rel.mean():+.4f} val x1000 {1000*Q.val.mean():+.3f}; keys best {A.rel.max():+.4f} median {A.rel.median():+.4f}, best val {1000*A.val.max():+.3f}")
print(f"  rank by score {(A.rel > Q.rel.mean()).sum()+1}, by marginal value {(A.val > Q.val.mean()).sum()+1}; by h {Q.groupby('h').rel.mean().round(4).to_dict()}; by asset {Q.groupby('a').rel.mean().round(4).to_dict()}")
qd = Q.groupby(Q["T"] // 86400).rel.mean(); print("  by day", {str(pd.Timestamp(d * 86400, unit='s').date())[5:]: round(v, 3) for d, v in qd.items()})
pd.DataFrame(fc, columns=["asset", "T", "counts"]).to_parquet(f"labdata/m_{POT}/december.parquet", index=False); print("forecasts", len(fc), f"{time.time()-t0:.0f}s\ndone")
