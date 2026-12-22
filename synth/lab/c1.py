"""Crypto density model on long history. Splits by time only: train 2023-03..2025-12, validation 2026-01..05 (early
stopping, scale/shape calibration), test 2026-06..11 against the deployed model (dep, no sampling noise). Then refit up to
2026-11-30 and score December 2026 rounds (never used for any choice here) against every published key."""
import os, sys, time
import numpy as np, pandas as pd, lightgbm as lgb
from scipy import stats, optimize
sys.path[:0] = ["synth/lab", "synth"]
import clib as L
POT = os.environ.get("POT", "1h"); HS = [5, 15, 30, 60] if POT == "1h" else [5, 30, 180, 1440]
ASSETS = ["BTC", "ETH", "SOL", "XRP", "HYPE"]
ts = lambda s: int(pd.Timestamp(s, tz="UTC").timestamp())
bars = {a: L.Bars(L.load(a)) for a in ASSETS[:4]}; bars["HYPE"] = L.Bars(L.load("HYPE", m0="2025-06", market="um"))
rows = {h: [] for h in HS}
for i, a in enumerate(ASSETS):
    b = bars[a]; g0, g1 = b.t0 + 45 * 86400, b.t0 + 60 * (b.n - 1)
    step = 900 if POT == "1h" else 1800
    off = 0 if POT == "1h" else 60 * (i % 5)
    T = np.arange((g0 // step + 1) * step + off, g1, step)
    for h in HS:
        X = L.features(b, T, h, btc=None if a == "BTC" else bars["BTC"]); X["asset"] = i; X["_a"] = a
        rows[h].append(X)
D = {h: pd.concat(v, ignore_index=True) for h, v in rows.items()}
print("rows", {h: len(x) for h, x in D.items()}, flush=True)
SPL = [ts("2026-01-01"), ts("2026-06-01"), ts("2026-12-01")]


def nll_t(par, r, s):
    a, lnu = par; nu = 2.05 + np.exp(lnu); sc = s * np.exp(a) * np.sqrt((nu - 2) / nu)
    return -np.mean(stats.t.logpdf(r / sc, nu) - np.log(sc))


def fit(X, tr, va, h, rounds=None):
    fe = [c for c in X.columns if not c.startswith("_")]
    y = (X["_rvT"] - X["_base"]).to_numpy(); good = np.isfinite(X["_ret"]) & np.isfinite(y) & np.isfinite(X["rv40320"])
    tr = tr & good; p = dict(objective="regression", learning_rate=0.04, num_leaves=31, min_data_in_leaf=400, feature_fraction=.5,
                             bagging_fraction=.7, bagging_freq=1, lambda_l2=20, verbose=-1, num_threads=4)
    dtr = lgb.Dataset(X.loc[tr, fe], y[tr], categorical_feature=["asset", "dow"])
    if rounds is None:
        va_ = va & good
        m = lgb.train(p, dtr, 1500, valid_sets=[lgb.Dataset(X.loc[va_, fe], y[va_])], callbacks=[lgb.early_stopping(60, verbose=False)])
        rounds = m.best_iteration
    else:
        m = lgb.train(p, dtr, rounds)
    return m, fe, rounds


res, models = [], {}
for h in HS:
    X = D[h]; t = X["_T"].to_numpy(); t0 = time.time()
    tr, va, te = t < SPL[0] - 60 * h - 86400, (t >= SPL[0]) & (t < SPL[1] - 60 * h), (t >= SPL[1]) & (t < SPL[2] - 60 * h)
    m, fe, nr = fit(X, tr, va, h)
    pr = m.predict(X[fe]); X["_ls"] = 0.5 * (X["_base"].to_numpy() + pr + np.log(h))       # log sd before calibration
    gv = va & np.isfinite(X["_ret"].to_numpy()) & np.isfinite(X["_ls"].to_numpy()) & np.isfinite(X["rv40320"].to_numpy())
    par = optimize.minimize(nll_t, [0.1, 1.0], args=(X["_ret"].to_numpy()[gv], np.exp(X["_ls"].to_numpy()[gv])), method="Nelder-Mead").x
    y = (X["_rvT"] - X["_base"]).to_numpy(); gt = te & np.isfinite(y) & np.isfinite(pr)
    r2 = 1 - np.var(y[gt] - pr[gt]) / np.var(y[gt])
    imp = pd.Series(m.feature_importance("gain"), fe).nlargest(10); imp = (imp / m.feature_importance("gain").sum()).round(3).to_dict()
    print(f"h{h}: rounds {nr}, test R2 of log RV {r2:.3f}, scale {np.exp(par[0]):.3f} nu {2.05+np.exp(par[1]):.2f}, {time.time()-t0:.0f}s, top {imp}", flush=True)
    models[h] = (nr, par, fe)

# ---- test period: against dep without sampling noise, bins in units of the last day's volatility
import modeling as MO
rng = np.random.default_rng(7); tl, ti = (3600, 60) if POT == "1h" else (86400, 300)
NB = 20000 if POT == "1h" else 6000
MO.IV_ADJ_24H = None                                    # no option data for these months
out = []
cand = np.sort(rng.choice(np.unique(D[HS[0]]["_T"].to_numpy()[(D[HS[0]]["_T"] >= SPL[1]) & (D[HS[0]]["_T"] < SPL[2] - 90000)]), 700 if POT == "1h" else 350, replace=False))
look = {h: D[h].set_index(["_a", "_T"]) for h in HS}
t0 = time.time()
for a in ASSETS:
    b = bars[a]
    idx = pd.to_datetime(b.t0 + 60 * np.arange(b.n), unit="s", utc=True); cl = pd.Series(np.exp(b.lc), index=idx)
    for T in cand:
        T = int(T) if POT == "1h" else int(T // 3600 * 3600 + 60 * (ASSETS.index(a) % 5))
        M = int(b.idx(T))
        if M < 43200 or (a, T) not in look[HS[0]].index: continue
        ctx = cl.iloc[M - 43200:M - 2].to_frame("close")
        sim = np.array(MO.simulate(a, pd.Timestamp(T, unit="s", tz="UTC").isoformat(), ti, tl, NB, ctx, seed=T % 2**31)[2:])
        for h in HS:
            x = look[h].loc[(a, T)]
            if not np.isfinite(x["_ret"]) or not np.isfinite(x["_ls"]): continue
            s = np.sqrt(np.exp(x["_base"]) * h); k = int(np.searchsorted(L.EDGES, x["_ret"] / s, side="right"))
            z = np.log(sim[:, h * 60 // ti] / sim[:, 0]) / s
            pd_ = np.bincount(np.searchsorted(L.EDGES, z, side="right"), minlength=32) / len(z)
            a_, lnu = models[h][1]; nu = 2.05 + np.exp(lnu); sc = np.exp(x["_ls"] + a_) * np.sqrt((nu - 2) / nu)
            pm = L.bin_probs(lambda q: stats.t.cdf(q / sc, nu), np.array([s]))[0]
            out.append((a, T, h, np.log(L.kt(pd_[k])), np.log(L.kt(pm[k]))))
O = pd.DataFrame(out, columns=["a", "T", "h", "dep", "new"]); O["d"] = O["new"] - O["dep"]; O["day"] = O["T"] // 86400
print(f"\nTEST 2026-06..11 ({len(O)} rows, {time.time()-t0:.0f}s): new minus dep (no noise) per row {O.d.mean():+.4f}; by h {O.groupby('h').d.mean().round(4).to_dict()}; by asset {O.groupby('a').d.mean().round(4).to_dict()}")
w = O.groupby(pd.to_datetime(O["T"], unit="s").dt.to_period("M")).d.mean().round(4); print("  by month", {str(k): v for k, v in w.items()})
dm = O.groupby("day").d.mean(); print(f"  days better {(dm>0).sum()} of {len(dm)}; t-stat over days {dm.mean()/dm.std()*np.sqrt(len(dm)):.1f}")

# ---- December 2026 (unseen): refit on everything before December, compare with every published key
P = {}
for h in HS:
    X = D[h]; t = X["_T"].to_numpy(); m, fe, _ = fit(X, t < SPL[2] - 60 * h - 7200, None, h, rounds=int(models[h][0] * 1.1))
    m.save_model(f"labdata/{POT}_h{h}.txt")
    de = t >= SPL[2]; ls = 0.5 * (X["_base"].to_numpy()[de] + m.predict(X.loc[de, fe]) + np.log(h))
    for a, T, v in zip(X["_a"].to_numpy()[de], t[de], ls): P[(a, int(T), h)] = v
import io, pyarrow.parquet as pq
rq = lambda rel: (lambda r: None if r is None else pq.read_table(io.BytesIO(r)).to_pandas())(L.fetch(L.B + rel))
sec = lambda x: np.where(x.astype("int64") > 1e11, x.astype("int64") // 1000, x.astype("int64"))
comp = "1h" if POT == "1h" else "24h"; keys, mine = [], []
for day in pd.date_range("2026-12-01", "2026-12-20"):
    c = rq(f"bx_pot_credit/binned/competition={comp}/date={day:%Y-%m-%d}/counts.parquet")
    if c is None: print("no counts", day.date()); continue
    c = c[c["asset"].isin(ASSETS)].copy(); c["T"] = sec(c["start_time"])
    if POT == "1h": c = c[c["T"] % 900 == 0]
    else: c = c[(c["T"] % 3600) // 60 == c["asset"].map({a: i % 5 for i, a in enumerate(ASSETS)})]
    px = []
    for k in range(27 if comp == "1h" else 51):
        u = day + pd.Timedelta(hours=k); p = rq(f"prices/date={u:%Y-%m-%d}/hour={u:%H}/prices.parquet")
        if p is not None: px.append(p[p["asset"].isin(ASSETS)][["asset", "grid_ts", "price"]])
    p = pd.concat(px); p["G"] = sec(p["grid_ts"]); p = p.drop_duplicates(["asset", "G"]).set_index(["asset", "G"])["price"].astype(float).to_dict()
    for (a, T), g in c.groupby(["asset", "T"]):
        s1 = float(g["sigma"].iloc[0]); p0 = p.get((a, T))
        for h in HS:
            p1 = p.get((a, T + 60 * h)); ls = P.get((a, int(T), h))
            if p0 is None or p1 is None or ls is None or not np.isfinite(ls): continue
            s = s1 * np.sqrt(h / 60); r = np.log(p1 / p0); k = int(np.searchsorted(L.EDGES, r / s, side="right"))
            ck = g[f"h{h}_b{k:02d}"].to_numpy(float); q = (ck + .5) / (g["n"].to_numpy(float) + 16); mx = q.mean()
            keys.append(pd.DataFrame({"uid": g["uid"].to_numpy(), "T": T, "h": h, "rel": np.log(q / mx), "val": np.log(.95 + .05 * q / mx)}))
            a_, lnu = models[h][1]; nu = 2.05 + np.exp(lnu); sc = np.exp(ls + a_) * np.sqrt((nu - 2) / nu)
            pm = L.kt(L.bin_probs(lambda qq: stats.t.cdf(qq / sc, nu), np.array([s]))[0][k])
            mine.append((a, T, h, np.log(pm / mx), np.log(.95 + .05 * pm / mx), s1, r))
K = pd.concat(keys, ignore_index=True); Q = pd.DataFrame(mine, columns=["a", "T", "h", "rel", "val", "sigma", "r"])
n = K.groupby("uid").size(); A = K[K.uid.isin(n[n >= .6 * n.max()].index)].groupby("uid")[["rel", "val"]].mean()
print(f"\nDECEMBER 1-20 vs {len(A)} published keys, rows {len(Q)}: new model rel {Q.rel.mean():+.4f} val x1000 {1000*Q.val.mean():+.3f}; keys best {A.rel.max():+.4f} median {A.rel.median():+.4f}, best val {1000*A.val.max():+.3f}")
print(f"  rank by score {(A.rel > Q.rel.mean()).sum()+1}, by marginal value {(A.val > Q.val.mean()).sum()+1}; by h {Q.groupby('h').rel.mean().round(4).to_dict()}; by asset {Q.groupby('a').rel.mean().round(4).to_dict()}")
qd = Q.groupby(Q["T"] // 86400).rel.mean(); print("  by day", {str(pd.Timestamp(d * 86400, unit='s').date())[5:]: round(v, 3) for d, v in qd.items()})
top = A.rel.nlargest(5).index; K["day"] = K["T"] // 86400; kd = K[K.uid.isin(top)].groupby(["day", "uid"]).rel.mean().unstack()
print("  days we beat the best 5 keys (each):", {int(u): f"{int((qd > kd[u]).sum())}/{int(kd[u].notna().sum())}" for u in top})
Q.to_parquet(f"labdata/{POT}_december.parquet"); print("done")
