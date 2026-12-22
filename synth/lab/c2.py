"""Improvement candidates for the crypto model, chosen on 2026-01..05 only, confirmed on 2026-06..11. December is NOT read.
E0 log-RV regression + Student-t; E1 one more booster on the log score itself; E2 one-second realised measures as a
second stage (residual learning, trained from 2025-02); E3 average of several targets/seeds and a linear model;
E4 shape by regime; E5 is there any usable drift?"""
import os, sys, time
import numpy as np, pandas as pd, lightgbm as lgb
from scipy import stats, optimize
sys.path[:0] = ["synth/lab"]
import clib as L, sec as S
POT = os.environ.get("POT", "1h"); HS = [5, 15, 30, 60] if POT == "1h" else [5, 30, 180, 1440]
ASSETS = ["BTC", "ETH", "SOL", "XRP", "HYPE"]; ts = lambda s: int(pd.Timestamp(s, tz="UTC").timestamp())
bars = {a: L.Bars(L.load(a)) for a in ASSETS[:4]}; bars["HYPE"] = L.Bars(L.load("HYPE", m0="2025-06", market="um"))
t0 = time.time(); secd = {a: S.load(a) for a in ASSETS[:4]}; print(f"1-second data {time.time()-t0:.0f}s", flush=True)
V0, V1, V2 = ts("2026-01-01"), ts("2026-06-01"), ts("2026-12-01")
nu_of = lambda x: 2.05 + np.exp(x)


def logp(r, s, a, lnu, sref):
    """binned, smoothed log score of a Student-t with sd s*exp(a); bins 0.4 * sref"""
    nu = nu_of(lnu); sc = s * np.exp(a) * np.sqrt((nu - 2) / nu); z = r / sref; k = np.clip(np.floor((z + 6) / .4), -1, 30)
    lo = np.where(k < 0, -np.inf, -6 + .4 * k); hi = np.where(k >= 30, np.inf, -6 + .4 * (k + 1))
    return np.log(L.kt(np.maximum(stats.t.cdf(hi * sref / sc, nu) - stats.t.cdf(lo * sref / sc, nu), 0)))


def cal(r, ls):
    f = lambda p: -np.mean(stats.t.logpdf(r / (np.exp(ls + p[0]) * np.sqrt((nu_of(p[1]) - 2) / nu_of(p[1]))), nu_of(p[1])) - ls - p[0] - .5 * np.log((nu_of(p[1]) - 2) / nu_of(p[1])))
    return optimize.minimize(f, [0.1, 1.0], method="Nelder-Mead").x


for h in HS:
    X = []
    for i, a in enumerate(ASSETS):
        b = bars[a]; step = 900 if POT == "1h" else 1800; off = 0 if POT == "1h" else 60 * (i % 5)
        T = np.arange(((b.t0 + 45 * 86400) // step + 1) * step + off, min(b.t0 + 60 * (b.n - 1), V2 - 60 * h), step)
        x = L.features(b, T, h, btc=None if a == "BTC" else bars["BTC"]); x["asset"] = i
        if a in secd: x = pd.concat([x, S.sec_features(secd[a], b, T, x["_base"].to_numpy())], axis=1)
        X.append(x)
    X = pd.concat(X, ignore_index=True); fs = [c for c in X.columns if c.split("_")[0] in ("s1", "s5", "s15", "act")]
    fe = [c for c in X.columns if not c.startswith("_") and c not in fs]
    y = (X["_rvT"] - X["_base"]).to_numpy(); r = X["_ret"].to_numpy(); base = X["_base"].to_numpy(); t = X["_T"].to_numpy()
    g = np.isfinite(y) & np.isfinite(r) & np.isfinite(X["rv40320"].to_numpy()); sref = np.exp(.5 * base) * np.sqrt(h)
    TR = g & (t < V0 - 60 * h - 86400); VA = g & (t >= V0) & (t < V1 - 60 * h); TE = g & (t >= V1)
    lsf = lambda p: .5 * (base + p + np.log(h)); day = t // 86400; R = {}
    def rep(name, ls, sub=None):
        c = cal(r[VA], ls[VA]); lp = np.full(len(r), np.nan); m = VA | TE; lp[m] = logp(r[m], np.exp(ls[m]), c[0], c[1], sref[m]); R[name] = lp
        d = lp - R["E0"]; dd = pd.Series(d[TE]).groupby(day[TE]).mean()
        print(f"  h{h:<5d}{name:26s} valid {np.nanmean(lp[VA]):+.4f} ({np.nanmean(d[VA]):+.4f})  test {np.nanmean(lp[TE]):+.4f} ({np.nanmean(d[TE]):+.4f}, t {dd.mean()/(dd.std()+1e-12)*np.sqrt(len(dd)):+.1f}, days+ {(dd>0).mean():.2f})  a {c[0]:+.3f} nu {nu_of(c[1]):.2f}", flush=True)
        return c
    base_p = dict(learning_rate=.04, num_leaves=31, min_data_in_leaf=400, feature_fraction=.5, bagging_fraction=.7, bagging_freq=1, lambda_l2=20, verbose=-1, num_threads=4)
    def reg(target, feats, tr, seed=0, init=None, rounds=None, **kw):
        p = {**base_p, "objective": "regression", "seed": seed, **kw}; cat = [c for c in ("asset", "dow") if c in feats]
        ds = lgb.Dataset(X.loc[tr, feats], target[tr], categorical_feature=cat, init_score=None if init is None else init[tr])
        dv = lgb.Dataset(X.loc[VA, feats], target[VA], init_score=None if init is None else init[VA], reference=ds)
        m = lgb.train(p, ds, 1500, valid_sets=[dv], callbacks=[lgb.early_stopping(60, verbose=False)])
        return m.predict(X[feats]) + (0 if init is None else init)
    p0 = reg(y, fe, TR); rep("E0", lsf(p0))
    p1 = reg(y, fe, TR, seed=1, num_leaves=63, min_data_in_leaf=1000, learning_rate=.03); p2 = reg(y, fe, TR & (t >= ts("2024-07-01")), seed=2)
    Z = X[[c for c in fe if c not in ("asset", "dow", "utc_min", "ny_min", "dom", "mo_end")]].to_numpy(float); mu = np.nanmean(Z[TR], 0); sd = np.nanstd(Z[TR], 0) + 1e-9
    Z = np.nan_to_num((np.clip(Z, mu - 5 * sd, mu + 5 * sd) - mu) / sd); hr = pd.get_dummies(X["ny_min"] // 60).to_numpy(float); wd = pd.get_dummies(X["dow"]).to_numpy(float); As = pd.get_dummies(X["asset"]).to_numpy(float)
    ZZ = np.column_stack([np.ones(len(Z)), Z, hr, wd, As]); G = ZZ[TR].T @ ZZ[TR] + 50 * np.eye(ZZ.shape[1]); pl = ZZ @ np.linalg.solve(G, ZZ[TR].T @ y[TR]); del ZZ, Z
    rep("linear HAR", lsf(pl)); rep("E3 avg(3 GBM)", lsf((p0 + p1 + p2) / 3)); pe = (p0 + p1 + p2) / 3 * .75 + pl * .25; rep("E3 avg(3 GBM .75 + lin .25)", lsf(pe))
    # E2: second stage on the one-second measures (assets with 1s data), trained on 2025-02..12
    has = np.isfinite(X["s5_60"].to_numpy()); tr2 = TR & has & (t >= ts("2025-02-01")); f2 = fs + ["rv5", "rv15", "rv60", "pk15", "pk60", "asset", "ny_min", "aret5"]
    q = reg(y, f2, tr2, init=pe, min_data_in_leaf=300, learning_rate=.03, num_leaves=15); q = np.where(has, q, pe); rep("E2 +1s measures", lsf(q))
    q0 = reg(y, ["rv5", "rv15", "rv60", "pk15", "pk60", "asset", "ny_min", "aret5"], tr2, init=pe, min_data_in_leaf=300, learning_rate=.03, num_leaves=15); rep("   (control: refit w/o 1s)", lsf(np.where(has, q0, pe)))
    # E1: booster on the t log score, starting from the best prediction so far
    ls0 = lsf(q); c = cal(r[TR & (t >= ts("2025-02-01"))], ls0[TR & (t >= ts("2025-02-01"))]); nu = nu_of(c[1]); sc = np.exp(ls0 + c[0]) * np.sqrt((nu - 2) / nu)
    def obj(pred, ds):
        w = ds.r2 * np.exp(-2 * pred); u = w / (1 + w); return 1 - (nu + 1) * u, np.maximum(2 * (nu + 1) * u * (1 - u), .3)
    def fev(pred, ds): return "nll", float(np.mean(pred + (nu + 1) / 2 * np.log1p(ds.r2 * np.exp(-2 * pred)))), False
    allf = fe + fs; trn = TR & (t >= ts("2024-01-01"))
    mk = lambda m, ref=None: lgb.Dataset(X.loc[m, allf], np.zeros(m.sum()), categorical_feature=["asset", "dow"], reference=ref)
    a1 = mk(trn); a1.r2 = r[trn] ** 2 / nu / sc[trn] ** 2; a2 = mk(VA, a1); a2.r2 = r[VA] ** 2 / nu / sc[VA] ** 2
    m = lgb.train({**base_p, "objective": obj, "learning_rate": .02, "num_leaves": 15, "min_data_in_leaf": 2000}, a1, 600, valid_sets=[a2], feval=fev, callbacks=[lgb.early_stopping(50, verbose=False)])
    rep(f"E1 +score booster ({m.best_iteration})", ls0 + m.predict(X[allf], num_iteration=m.best_iteration))
    # E4: does the best shape depend on the regime?  (terciles of predicted level relative to the last day)
    for k_, (lo, hi) in enumerate([(0, 1 / 3), (1 / 3, 2 / 3), (2 / 3, 1)]):
        qs = np.quantile(q[VA], [lo, hi]); mm = VA & (q >= qs[0]) & (q <= qs[1]); c_ = cal(r[mm], lsf(q)[mm]); print(f"     regime {k_}: a {c_[0]:+.3f} nu {nu_of(c_[1]):.2f}", end="")
    print()
    # E5: drift
    zr = np.clip(r / np.exp(lsf(q)), -5, 5); fd = [c for c in fe if c.startswith(("ret", "imb", "b_ret"))] + ["ny_min", "asset", "rv5", "rv60"]
    pdft = reg(zr, fd, TR, min_data_in_leaf=3000, num_leaves=7, learning_rate=.02)
    ic = lambda m: np.corrcoef(pdft[m], zr[m])[0, 1]; print(f"     drift: IC valid {ic(VA):+.4f} test {ic(TE):+.4f}; one-lag IC test: " + " ".join(f"{c} {np.corrcoef(np.nan_to_num(X.loc[TE, c]), zr[TE])[0,1]:+.3f}" for c in fd if c not in ("ny_min", "asset", "rv5", "rv60")), flush=True)
print("done")
