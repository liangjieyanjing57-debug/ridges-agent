"""Accuracy sprint: does the options market know something the price history does not? Deribit implied variance of exactly the coming
window (interpolated between expiries, hourly, from public trades) as an extra input. Paired walk-forward test before December."""
import io, json, os, sys, time
import numpy as np, pandas as pd, lightgbm as lgb, pyarrow.parquet as pq
from scipy import stats, optimize
sys.path[:0] = ["synth/lab", "synth/nf"]
import clib as L, elib as E, events as EV, v3lib as V3
POT = os.environ["POT"]; HS = [5, 15, 30, 60] if POT == "1h" else [5, 30, 180, 1440]; EQ = POT == "24h_eq"; LAST = int(os.environ.get("LAST", "3"))
ts = lambda s: int(pd.Timestamp(s, tz="UTC").timestamp()); nu_of = lambda x: 2.05 + np.exp(x)
A24 = ["BTC", "ETH", "SOL", "XRP", "HYPE", "XAU", "SP500", "NVDAX", "GOOGLX", "TSLAX", "AAPLX", "WTIOIL", "SPCX"]
CR = A24[:5]; END = ts("2026-12-21")
MAIN = {"XAU": ("XAU", "2025-12", 2), "SP500": ("SPY", "2026-04", 1), "NVDAX": ("NVDA", "2026-03", 0), "GOOGLX": ("GOOGL", "2026-03", 0),
        "TSLAX": ("TSLA", "2026-01", 0), "AAPLX": ("AAPL", "2026-04", 0), "WTIOIL": ("CL", "2026-04", 3), "SPCX": ("SPCX", "2026-05", 0)}
EXTRA = {"AMZN": ("AMZN", "2026-02", 0), "META": ("META", "2026-03", 0), "MSFT": ("MSFT", "2026-04", 0), "COIN": ("COIN", "2026-02", 0), "HOOD": ("HOOD", "2026-02", 0),
         "INTC": ("INTC", "2026-02", 0), "MSTR": ("MSTR", "2026-02", 0), "QQQ": ("QQQ", "2026-04", 1), "XAG": ("XAG", "2026-01", 2), "BZ": ("BZ", "2026-04", 3)}
MORE = {**{a: (a, m, 0) for m, q in {"2026-02": "PLTR CRCL", "2026-04": "AVGO BABA MU SNDK TSM", "2026-05": "AMD ARM BE COHR CRWV CSCO DIS FLNC HD JPM LITE MRVL NBIS ORCL QCOM RKLB UBER USAR V WDC WMT",
        "2026-06": "AAOI ADBE ALAB AMAT ASML ASTS BMNR BX CIEN COST CRDO CRM CRWD DELL DKNG EBAY GLW GME HIMS HPE IBM IREN KLAC LLY LRCX NFLX NOW NVO ONDS RIVN SMCI ZM"}.items() for a in q.split()},
        **{a: (a, m, 1) for a, m in (("IWM", "2026-06"), ("SOXL", "2026-05"), ("TQQQ", "2026-06"), ("XLE", "2026-06"))}, **{a: (a, m, 2) for a, m in (("XPT", "2026-01"), ("XPD", "2026-01"), ("COPPER", "2026-03"), ("XAUT", "2026-03"))}, "NATGAS": ("NATGAS", "2026-04", 3)}
if os.environ.get("MORE") == "1": EXTRA = {**EXTRA, **MORE}
V0, V1, V2 = (ts("2026-09-01"), ts("2026-10-01"), ts("2026-12-01")) if EQ else (ts("2026-01-01"), ts("2026-06-01"), ts("2026-12-01"))
off = lambda a: 0 if POT == "1h" or a not in A24 else 60 * (A24.index(a) % 5)
sec = lambda x: np.where(x.astype("int64") > 1e11, x.astype("int64") // 1000, x.astype("int64"))
rq = lambda rel: (lambda r: None if r is None else pq.read_table(io.BytesIO(r)).to_pandas())(L.fetch(L.B + rel))


def dvol(ccy):
    f = f"{L.DIR}/dvol21_{ccy}.parquet"
    if os.path.exists(f): return pd.read_parquet(f)
    out, a = [], ts("2021-04-01")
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
            d = DV[ccy]; k = np.searchsorted(d["t"].to_numpy(), np.asarray(T) - 3600 - 60 * last, side="right") - 1; k0 = k; k = np.maximum(k, 0)
            lv = np.where(k0 < 24, np.nan, 2 * np.log(d["v"].to_numpy()[k] / 100) - np.log(365 * 1440)); x[f"iv_{ccy}"] = lv - x["_base"]; x[f"iv_{ccy}_ch"] = lv - (2 * np.log(d["v"].to_numpy()[np.maximum(k - 24, 0)] / 100) - np.log(365 * 1440))
    vr_features(b, T, x, last)
    if a in THIN: settle_target(b, T, h, x)
    return pd.concat([x, EV.features(T, h)], axis=1)


t0 = time.time(); BARS, PROF, RAW = {}, {}, {}
if EQ:
    for a, (s, m, _) in {**MAIN, **EXTRA}.items(): RAW[a] = L.load(s, m0=m, market="um"); BARS[a] = L.Bars(RAW[a]); PROF[a] = E.Profile(BARS[a])
else:
    for a in CR[:4]: BARS[a] = L.Bars(L.load(a, m0=os.environ.get("M0", "2023-01")))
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



import torch, torch.nn as nn
torch.set_num_threads(4); os.makedirs("pub", exist_ok=True)
h = int(os.environ["ACC_H"]); LB = 2; nr, fe0 = rounds_of(h), META[str(h)]["fe"]; NW = json.loads(os.environ.get("NET", '{"width": [384, 192, 96], "epochs": 16, "drop": 0.2}')); RM = float(os.environ.get("ROUNDS_X", "1")); K = int(os.environ.get("FOLDS_K", "8"))
nr = int(nr * RM); MICRO, SEASON = (not EQ) and h < 1000, h < 1000 if not EQ else h <= 30; st = 600 if EQ and h <= 30 else step
MIC = {a: V3.Micro(pd.read_parquet(f"micro/{a}.parquet")) for a in V3.MAJ} if MICRO else {}
NID = 8 if EQ else 5           # the network knows the eight scored assets by number; every other one shares the last slot


def rows(a, i, T, b=None, p=None):
    b, p = b or BARS[a], p or PROF.get(a); x = build(a, b, p, T, h, cls(a), i, LB)
    if MICRO:
        for k, v in V3.micro_features(a, MIC, T, x["_base"].to_numpy()).items(): x[k] = v
    x["_main"] = (a in MAIN) if EQ else True; x["_i"] = i; x["_n"] = (np.asarray(T, "int64") - off(a)) // st; return x


X = pd.concat([rows(a, i, np.arange(((BARS[a].t0 + warm) // st + 1) * st + off(a), min(BARS[a].t0 + 60 * (BARS[a].n - 1), V2 - 60 * h), st)) for i, a in enumerate(ASSETS)], ignore_index=True)
r = X["_ret"].to_numpy(); t = X["_T"].to_numpy(); base = X["_base"].to_numpy(); mn = X["_main"].to_numpy(bool); ii = X["_i"].to_numpy(); w0 = np.where(mn, 1., np.where(ii < 18, .5, float(os.environ.get("WMORE", ".5")))); y = (X["_rvT"] - X["_base"]).to_numpy(); emb = 60 * h + (7200 if EQ else 86400)
g = np.isfinite(y) & np.isfinite(r) & np.isfinite(X["dev2880" if EQ else "rv40320"].to_numpy()); nid = np.minimum(ii, NID - 1) if not EQ else np.where(ii < 8, ii, 8); NID = NID + EQ
if SEASON:
    sa = np.minimum(ii, 99); A = len(ASSETS); q = np.where(g, y, np.nan); f = V3.seas_dynamic(X["_n"].to_numpy(), ii, q, A, st)
    for k, v in f.items(): X[k] = v
    TAB = V3.seas_table(X["_n"].to_numpy(), ii, q, A, st, int(V2 // st)); np.savez_compressed(f"pub/seas_{h}.npz", step=st, assets=np.array(ASSETS), **{k: v.astype("float32") for k, v in TAB.items()})

class Curve:
    """implied total variance between two moments, from the last full hour's quotes by expiry"""
    def __init__(s, d):
        s.h, s.x = {}, {}
        for t_, g_ in d.groupby("t"): e = g_["e"].to_numpy("int64"); o = np.argsort(e); w = np.maximum.accumulate((g_["ivm"].to_numpy()[o] / 100) ** 2 * (e[o] - t_)); s.h[int(t_)] = (np.concatenate([[t_], e[o]]).astype(float), np.concatenate([[0.], w]))
    def window(s, T, h):
        """log variance per minute over (T, T + h minutes]"""
        out = np.full(len(T), np.nan)
        for k, T_ in enumerate(np.asarray(T, "int64")):
            q = s.h.get(int((T_ - 180) // 3600 * 3600))
            if q is None or q[0][-1] < T_ + 60 * h or len(q[0]) < 3: continue
            a, b = np.interp([T_, T_ + 60 * h], q[0], q[1]); v = (b - a) / (365 * 86400) / h; out[k] = np.log(v + 1e-12) if v > 0 else np.nan
        return out


Q = pd.read_parquet("synth/data/opt_iv.parquet"); IV = {c: Curve(Q[Q["c"] == c]) for c in ("BTC", "ETH")}
for c, q in IV.items():
    u_, inv = np.unique(t, return_inverse=True); v = q.window(u_, h)[inv]; b = BARS[c]; e = b.idx(u_) - LB; bb = L.lg(b.win(b.c_r2, e - 1439, e))[inv]; b7 = L.lg(b.win(b.c_r2, e - 10079, e))[inv]; X[f"ox_{c}_own"] = (v - base).astype("float32"); X[f"ox_{c}_rel"] = (v - bb).astype("float32"); X[f"ox_{c}_rel7"] = (v - b7).astype("float32")
print("rows with implied variance", float(np.isfinite(X["ox_BTC_rel"]).mean()), f"{time.time()-t0:.0f}s", flush=True)
fe = fe0 + [c for c in X.columns if c.startswith(("m_", "mk_", "se_"))]; print(f"rows {g.sum()} main {(g & mn).sum()} inputs {len(fe)} {time.time()-t0:.0f}s", flush=True)
sref = np.exp(.5 * base) * np.sqrt(h)


def net(Z, yy, w, seed, width, epochs, drop=.1, wd=1e-3, lr=2e-3, bs=4096):
    torch.manual_seed(seed); d = Z.shape[1]; L_, p = [], d
    for q in width: L_ += [nn.Linear(p, q), nn.SiLU(), nn.Dropout(drop)]; p = q
    m = nn.Sequential(*L_, nn.Linear(p, 1)); opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=wd); n = len(yy); steps = epochs * (n // bs + 1); sch = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=lr, total_steps=steps, pct_start=.15)
    X_, y_, w_ = torch.from_numpy(Z), torch.from_numpy(yy.astype("float32")), torch.from_numpy(w.astype("float32")); m.train()
    for e in range(epochs):
        o = torch.randperm(n)
        for k in range(0, n, bs):
            j = o[k:k + bs]; q = m(X_[j]).squeeze(1); l = (w_[j] * nn.functional.huber_loss(q, y_[j], delta=2., reduction="none")).mean(); opt.zero_grad(); l.backward(); nn.utils.clip_grad_norm_(m.parameters(), 1.); opt.step(); sch.step()
    m.eval(); return m


def npred(m, Z):
    with torch.no_grad(): return np.concatenate([m(torch.from_numpy(Z[k:k + 100000])).squeeze(1).numpy() for k in range(0, len(Z), 100000)])


def trees(tr, seeds): return [lgb.train({**P, "seed": s_}, lgb.Dataset(X.loc[tr, fe], y[tr], weight=w0[tr]), nr) for s_ in seeds]
def nets(tr, seeds): Z, sc = V3.design(X.loc[tr], fe, nid[tr], NID); b = float(np.average(y[tr], weights=w0[tr])); return [net(Z, y[tr] - b, w0[tr], s_, **NW) for s_ in seeds], sc, b


def boost(tr, l0, c, rounds):
    nu = nu_of(c[1]); s_ = np.exp(l0[tr] + c[0]) * np.sqrt((nu - 2) / nu)
    def obj(q, d): u = d.r2 * np.exp(-2 * q); u = u / (1 + u); return (1 - (nu + 1) * u) * d.w, np.maximum(2 * (nu + 1) * u * (1 - u), .3) * d.w
    a1 = lgb.Dataset(X.loc[tr, fe], np.zeros(tr.sum())); a1.r2 = r[tr] ** 2 / nu / s_ ** 2; a1.w = w0[tr]
    return lgb.train({**P, "objective": obj, "learning_rate": .02, "num_leaves": 15 if not EQ else 7, "min_data_in_leaf": 2000}, a1, rounds)



OX = [c for c in X.columns if c.startswith("ox_")]; V3_mc = None
_d0 = V3.design
def design(x, fe_, ids, nid_, stat=None):
    Z, s_ = _d0(x, fe_, ids, nid_, stat); return (np.concatenate([Z, np.isnan(np.asarray(x["ox_BTC_rel"], "float32"))[:, None].astype("float32")], 1) if "ox_BTC_rel" in fe_ else Z), s_
FOLDS = [("2026-06-01", "2026-09-01"), ("2026-09-01", "2026-12-01")]; res, dd, im = {}, [], None
for f0, f1 in FOLDS:
    al = np.flatnonzero(g & (t < ts(f0) - emb)); te = np.flatnonzero(g & (t >= ts(f0)) & (t < ts(f1) - 60 * h)); dd.append(t[te] // 86400)
    def put(nme, p): l_ = .5 * (base[te] + p + np.log(h)); c = cal(r[te], l_); res.setdefault(nme, []).append(logp(r[te], l_, c, sref[te]))
    for nme, f_ in (("price only", fe), ("+ implied", fe + OX)):
        ms = [lgb.train({**P, "seed": s_}, lgb.Dataset(X.loc[al, f_], y[al]), nr) for s_ in (1, 2, 3)]; p3 = np.mean([m.predict(X.loc[te, f_]) for m in ms], 0); Z, sc = design(X.loc[al], f_, ii[al], 5); b_ = y[al].mean(); pn = np.mean([npred(net(Z, y[al] - b_, np.ones(len(al)), s_, **NW), design(X.loc[te], f_, ii[te], 5, sc)[0]) for s_ in (0, 1, 2)], 0) + b_
        put(f"trees {nme}", p3); put(f"network {nme}", pn); put(f"both {nme}", .5 * p3 + .5 * pn); G_ = dict(zip(f_, ms[0].feature_importance("gain")))
    print(f"  h{h} fold {f0} share of gain from implied inputs {sum(G_[c] for c in OX)/sum(G_.values()):.3f} {time.time()-t0:.0f}s", flush=True)
dd = np.concatenate(dd); ia = np.concatenate([ii[np.flatnonzero(g & (t >= ts(f0)) & (t < ts(f1) - 60 * h))] for f0, f1 in FOLDS])
for k in ("trees", "network", "both"):
    d = np.concatenate(res[f"{k} + implied"]) - np.concatenate(res[f"{k} price only"]); s_ = pd.Series(d).groupby(dd).mean(); print(f"  h{h:<5d}{k:8s} + implied variance vs price only x1000 {d.mean()*1000:+.2f} (t {s_.mean()/s_.std()*np.sqrt(len(s_)):+.1f}) folds " + " ".join(f"{(a_-b_).mean()*1000:+.2f}" for a_, b_ in zip(res[f"{k} + implied"], res[f"{k} price only"])) + " | " + " ".join(f"{ASSETS[q]} {d[ia == q].mean()*1000:+.1f}" for q in range(5)), flush=True)
print("done")
