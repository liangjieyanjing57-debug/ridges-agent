"""24h_eq density model on 7-12 months of 24/7 one-minute history (Binance stock/gold/oil perpetuals, closes only).
train .. 2026-08-31, validation 2026-09 (early stopping, scale, shape), test 2026-10..11 against dep. Then refit to
2026-11-30 and score December with the SCORER'S OWN price series (Hyperliquid px1m) as input and outcome: unseen."""
import io, os, sys, time
import numpy as np, pandas as pd, lightgbm as lgb, pyarrow.parquet as pq
from scipy import stats, optimize
sys.path[:0] = ["synth/lab", "synth"]
import clib as L, elib as E, modeling as MO
HS = [5, 30, 180, 1440]; ts = lambda s: int(pd.Timestamp(s, tz="UTC").timestamp())
MAIN = {"XAU": ("XAU", "2025-12", 2), "SP500": ("SPY", "2026-04", 1), "NVDAX": ("NVDA", "2026-03", 0), "GOOGLX": ("GOOGL", "2026-03", 0),
        "TSLAX": ("TSLA", "2026-01", 0), "AAPLX": ("AAPL", "2026-04", 0), "WTIOIL": ("CL", "2026-04", 3), "SPCX": ("SPCX", "2026-05", 0)}
EXTRA = {"AMZN": ("AMZN", "2026-02", 0), "META": ("META", "2026-03", 0), "MSFT": ("MSFT", "2026-04", 0), "COIN": ("COIN", "2026-02", 0), "HOOD": ("HOOD", "2026-02", 0),
         "INTC": ("INTC", "2026-02", 0), "MSTR": ("MSTR", "2026-02", 0), "QQQ": ("QQQ", "2026-04", 1), "XAG": ("XAG", "2026-01", 2), "BZ": ("BZ", "2026-04", 3)}
A24 = ["BTC", "ETH", "SOL", "XRP", "HYPE", "XAU", "SP500", "NVDAX", "GOOGLX", "TSLAX", "AAPLX", "WTIOIL", "SPCX"]
raw = {a: L.load(s, m0=m, market="um") for a, (s, m, _) in {**MAIN, **EXTRA}.items()}
S0, S1, S2 = ts("2026-09-01"), ts("2026-10-01"), ts("2026-12-01")
rows = {h: [] for h in HS}; B_ = {}; t0 = time.time()
for a, (s, m, cls) in {**MAIN, **EXTRA}.items():
    b = L.Bars(raw[a]); p = E.Profile(b); B_[a] = b; off = 60 * (A24.index(a) % 5) if a in A24 else 0
    T = np.arange(((b.t0 + 15 * 86400) // 1800 + 1) * 1800 + off, min(b.t0 + 60 * (b.n - 1), S2 - 60), 1800)
    for h in HS:
        x = E.features(b, p, T, h, cls); x["_a"] = a; x["_main"] = a in MAIN; rows[h].append(x)
D = {h: pd.concat(v, ignore_index=True) for h, v in rows.items()}; print("rows", len(D[5]), f"{time.time()-t0:.0f}s", flush=True)
nu_of = lambda x: 2.05 + np.exp(x)
P0 = dict(objective="regression", learning_rate=.03, num_leaves=15, min_data_in_leaf=600, feature_fraction=.5, bagging_fraction=.6, bagging_freq=1, lambda_l2=50, verbose=-1, num_threads=4)


def cal(r, ls):
    f = lambda p: -np.mean(stats.t.logpdf(r / (np.exp(ls + p[0]) * np.sqrt((nu_of(p[1]) - 2) / nu_of(p[1]))), nu_of(p[1])) - ls - p[0] - .5 * np.log((nu_of(p[1]) - 2) / nu_of(p[1])))
    return optimize.minimize(f, [0.1, 1.0], method="Nelder-Mead").x


M_ = {}
for h in HS:
    X = D[h]; t = X["_T"].to_numpy(); fe = [c for c in X.columns if not c.startswith("_")]; y = (X["_rvT"] - X["_base"]).to_numpy()
    g = np.isfinite(y) & np.isfinite(X["_ret"].to_numpy()) & np.isfinite(X["dev2880"].to_numpy()); w = np.where(X["_main"], 1.0, .5)
    tr, va, te = g & (t < S0 - 60 * h - 7200), g & (t >= S0) & (t < S1 - 60 * h), g & (t >= S1) & X["_main"].to_numpy()
    ds = lgb.Dataset(X.loc[tr, fe], y[tr], weight=w[tr], categorical_feature=["cls", "grp"]); dv = lgb.Dataset(X.loc[va, fe], y[va], reference=ds)
    m = lgb.train(P0, ds, 1200, valid_sets=[dv], callbacks=[lgb.early_stopping(60, verbose=False)]); pr = m.predict(X[fe])
    ls = .5 * (X["_base"].to_numpy() + pr + np.log(h)); X["_ls"] = ls; vm = va & X["_main"].to_numpy(); c = cal(X["_ret"].to_numpy()[vm], ls[vm]); M_[h] = (max(m.best_iteration, 30), c, fe)
    imp = pd.Series(m.feature_importance("gain"), fe); imp = (imp / imp.sum()).nlargest(8).round(3).to_dict()
    print(f"h{h}: rounds {m.best_iteration}, test R2 vs profile-only {1-np.var(y[te]-pr[te])/np.var(y[te]):.3f}, total R2 {1-np.var((y-pr)[te])/np.var(X['_rvT'].to_numpy()[te]):.3f}, a {c[0]:+.3f} nu {nu_of(c[1]):.2f}, top {imp}", flush=True)


def tprob(r, ls, c, s):
    nu = nu_of(c[1]); sc = np.exp(ls + c[0]) * np.sqrt((nu - 2) / nu); k = int(np.searchsorted(L.EDGES, r / s, side="right"))
    lo = -np.inf if k == 0 else L.EDGES[k - 1] * s; hi = np.inf if k == 31 else L.EDGES[k] * s
    return k, L.kt(max(stats.t.cdf(hi / sc, nu) - stats.t.cdf(lo / sc, nu), 0))


rng = np.random.default_rng(3); cand = np.sort(rng.choice(np.arange(S1 // 3600, (S2 - 90000) // 3600), 230, replace=False)) * 3600; out = []; t0 = time.time()
look = {h: D[h][D[h]["_main"]].set_index(["_a", "_T"])[["_ls", "_ret", "_pT"]].to_dict("index") for h in HS}
for a in MAIN:
    b = B_[a]; cl = pd.Series(np.exp(b.lc), index=pd.to_datetime(b.t0 + 60 * np.arange(b.n), unit="s", utc=True)); off = 60 * (A24.index(a) % 5)
    for T in cand + off:
        i = int(b.idx(T)); x5 = look[5].get((a, int(T)))
        if i < 43200 or x5 is None: continue
        sim = np.array(MO.simulate(a, pd.Timestamp(T, unit="s", tz="UTC").isoformat(), 300, 86400, 5000, cl.iloc[i - 43200:i - 2].to_frame("close"), seed=int(T) % 2**31)[2:])
        s1 = np.sqrt(np.mean(b.r[i - 1442:i - 2] ** 2) * 60) + 1e-6
        for h in HS:
            x = look[h].get((a, int(T)))
            if x is None or not np.isfinite(x["_ls"]) or not np.isfinite(x["_ret"]): continue
            s = s1 * np.sqrt(h / 60); k, q = tprob(x["_ret"], x["_ls"], M_[h][1], s); z = np.log(sim[:, h // 5] / sim[:, 0]) / s
            out.append((a, T, h, np.log(L.kt(np.mean(np.searchsorted(L.EDGES, z, side="right") == k))), np.log(q)))
O = pd.DataFrame(out, columns=["a", "T", "h", "dep", "new"]); O["d"] = O.new - O.dep; O["day"] = O["T"] // 86400; dm = O.groupby("day").d.mean(); wk = pd.to_datetime(O["T"], unit="s").dt.dayofweek
print(f"\nTEST 2026-10..11 ({len(O)} rows, {time.time()-t0:.0f}s): new minus dep (no noise) {O.d.mean():+.4f}; by h {O.groupby('h').d.mean().round(4).to_dict()}; by asset {O.groupby('a').d.mean().round(3).to_dict()}")
print(f"  by weekday {O.groupby(wk).d.mean().round(3).to_dict()}; days better {(dm>0).sum()}/{len(dm)}, t {dm.mean()/dm.std()*np.sqrt(len(dm)):.1f}")

# ---- December with the scorer's series
rq = lambda rel: (lambda r: None if r is None else pq.read_table(io.BytesIO(r)).to_pandas())(L.fetch(L.B + rel)); sec = lambda x: np.where(x.astype("int64") > 1e11, x.astype("int64") // 1000, x.astype("int64"))
px = rq("bx_pot_credit/px1m.parquet"); px["t"] = sec(px["minute_ts"]); pred = {}
for h in HS:
    X = D[h]; fe = M_[h][2]; y = (X["_rvT"] - X["_base"]).to_numpy(); g = np.isfinite(y) & np.isfinite(X["_ret"].to_numpy()) & np.isfinite(X["dev2880"].to_numpy()) & (X["_T"].to_numpy() < S2 - 60 * h - 7200)
    M_[h] += (lgb.train(P0, lgb.Dataset(X.loc[g, fe], y[g], weight=np.where(X["_main"], 1., .5)[g], categorical_feature=["cls", "grp"]), int(M_[h][0] * 1.15)),); M_[h][3].save_model(f"labdata/eq_h{h}.txt")
for a, (s, m, cls) in MAIN.items():
    q = px[px["asset"] == a].drop_duplicates("t").sort_values("t"); g0 = int(q["t"].iloc[0]); u = raw[a]; u = u[u["t"] < g0]
    cc = np.concatenate([u["close"].to_numpy(float) * float(q["close"].iloc[0]) / float(u["close"].iloc[-1]), q["close"].to_numpy(float)]); tt = np.concatenate([u["t"].to_numpy(), q["t"].to_numpy()])
    d = pd.Series(cc, tt); d = d.reindex(np.arange(tt[0], tt[-1] + 60, 60)).ffill(); d = pd.DataFrame({"t": d.index, "close": d.to_numpy()}); d["high"] = d["low"] = d["close"]; d["trades"] = d["volume"] = d["tbv"] = 0.0
    b = L.Bars(d); p = E.Profile(b); T = np.arange(S2, ts("2026-12-21"), 3600) + 60 * (A24.index(a) % 5)
    for h in HS:
        x = E.features(b, p, T, h, cls); ls = .5 * (x["_base"].to_numpy() + M_[h][3].predict(x[M_[h][2]]) + np.log(h)); prof = .5 * (x["_base"].to_numpy() + np.log(h))
        for tt_, v, v0 in zip(T, ls, prof): pred[(a, int(tt_), h)] = (v, v0)
keys, mine = [], []
for day in pd.date_range("2026-12-01", "2026-12-20"):
    c = rq(f"bx_pot_credit/binned/competition=24h/date={day:%Y-%m-%d}/counts.parquet")
    if c is None: print("no counts", day.date()); continue
    c = c[c["asset"].isin(list(MAIN))].copy(); c["T"] = sec(c["start_time"]); c = c[(c["T"] % 3600) // 60 == c["asset"].map({a: A24.index(a) % 5 for a in MAIN})]; fr = []
    for k in range(51):
        u = day + pd.Timedelta(hours=k); p = rq(f"prices/date={u:%Y-%m-%d}/hour={u:%H}/prices.parquet")
        if p is not None: fr.append(p[p["asset"].isin(list(MAIN))][["asset", "grid_ts", "price"]])
    p = pd.concat(fr); p["G"] = sec(p["grid_ts"]); p = p.drop_duplicates(["asset", "G"]).set_index(["asset", "G"])["price"].astype(float).to_dict()
    for (a, T), g in c.groupby(["asset", "T"]):
        s1 = float(g["sigma"].iloc[0]); p0 = p.get((a, T))
        for h in HS:
            p1 = p.get((a, T + 60 * h)); v = pred.get((a, int(T), h))
            if p0 is None or p1 is None or v is None or not np.isfinite(v[0]): continue
            s = s1 * np.sqrt(h / 60); k, qm = tprob(np.log(p1 / p0), v[0], M_[h][1], s); ck = g[f"h{h}_b{k:02d}"].to_numpy(float); q = (ck + .5) / (g["n"].to_numpy(float) + 16); mx = q.mean()
            keys.append(pd.DataFrame({"uid": g["uid"].to_numpy(), "T": T, "h": h, "rel": np.log(q / mx), "val": np.log(.95 + .05 * q / mx)})); mine.append((a, T, h, np.log(qm / mx), np.log(.95 + .05 * qm / mx), np.log(tprob(np.log(p1 / p0), v[1], M_[h][1], s)[1] / mx)))
K = pd.concat(keys, ignore_index=True); Q = pd.DataFrame(mine, columns=["a", "T", "h", "rel", "val", "prof"]); n = K.groupby("uid").size(); A = K[K.uid.isin(n[n >= .6 * n.max()].index)].groupby("uid")[["rel", "val"]].mean()
print(f"\nDECEMBER 1-20 vs {len(A)} published keys, rows {len(Q)}: new model rel {Q.rel.mean():+.4f} val x1000 {1000*Q.val.mean():+.3f} (profile only {Q.prof.mean():+.4f}); keys best {A.rel.max():+.4f} median {A.rel.median():+.4f}, best val {1000*A.val.max():+.3f}")
print(f"  rank by score {(A.rel > Q.rel.mean()).sum()+1}, by marginal value {(A.val > Q.val.mean()).sum()+1}; by h {Q.groupby('h').rel.mean().round(4).to_dict()}; by asset {Q.groupby('a').rel.mean().round(3).to_dict()}")
qd = Q.groupby(Q["T"] // 86400).rel.mean(); print("  by day", {str(pd.Timestamp(d * 86400, unit='s').date())[5:]: round(v, 3) for d, v in qd.items()})
Q.to_parquet("labdata/eq_december.parquet"); print("done")
