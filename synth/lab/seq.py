"""Accuracy sprint: does a network that reads the raw minute and 15-second sequences add to trees + network on ready-made inputs?
All horizons of a coin pot at once. Paired walk-forward test before December; public prices only."""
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
LB = 2; h = HS[0]; NW = json.loads(os.environ.get("NET", '{"width": [384, 192, 96], "epochs": 16, "drop": 0.2}')); RM = float(os.environ.get("ROUNDS_X", "1")); K = int(os.environ.get("FOLDS_K", "8"))
MICRO, SEASON = (not EQ) and h < 1000, h < 1000 if not EQ else h <= 30; st = 600 if EQ and h <= 30 else step
MIC = {a: V3.Micro(pd.read_parquet(f"micro/{a}.parquet")) for a in V3.MAJ} if MICRO else {}
NID = 8 if EQ else 5           # the network knows the eight scored assets by number; every other one shares the last slot


def rows(a, i, T, b=None, p=None):
    b, p = b or BARS[a], p or PROF.get(a); x = build(a, b, p, T, h, cls(a), i, LB)
    if MICRO:
        for k, v in V3.micro_features(a, MIC, T, x["_base"].to_numpy()).items(): x[k] = v
    x["_main"] = (a in MAIN) if EQ else True; x["_i"] = i; x["_n"] = (np.asarray(T, "int64") - off(a)) // st; return x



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



S0 = ts("2024-07-20"); FOLDS = [("2026-06-01", "2026-09-01"), ("2026-09-01", "2026-12-01")]; NA, NB = 240, 240; hmax = [q for q in HS if q < 1000]
D = {}
for h in hmax:
    MICRO = SEASON = True; st = step
    D[h] = pd.concat([rows(a, i, np.arange(((BARS[a].t0 + warm) // st + 1) * st + off(a), min(BARS[a].t0 + 60 * (BARS[a].n - 1), V2 - 60 * max(hmax)), st)) for i, a in enumerate(ASSETS)], ignore_index=True)
    X = D[h]; y = (X["_rvT"] - X["_base"]).to_numpy(); X["_y"] = np.where(np.isfinite(y) & np.isfinite(X["_ret"]) & np.isfinite(X["rv40320"]), y, np.nan)
    for k, v in V3.seas_dynamic(X["_n"].to_numpy(), X["_i"].to_numpy(), X["_y"].to_numpy(), len(ASSETS), st).items(): X[k] = v
    print("features", h, len(X), f"{time.time()-t0:.0f}s", flush=True)
X0 = D[hmax[0]]; t = X0["_T"].to_numpy(); ii = X0["_i"].to_numpy(); base = X0["_base"].to_numpy(); ok = np.all([np.isfinite(D[h]["_y"].to_numpy()) for h in hmax], 0); assert all((D[h]["_T"].to_numpy() == t).all() for h in hmax)
use = ok & (t >= S0); R0 = np.flatnonzero(use); print("rows for the sequence network", len(R0), flush=True)


def sequences(rowsel):
    """(n, 4, NA) minute channels and (n, 4, NB) 15-second channels, relative to the variance of the last day; float16"""
    A = np.zeros((len(rowsel), 4, NA), "float16"); B = np.zeros((len(rowsel), 4, NB), "float16")
    for i, a in enumerate(ASSETS):
        j = np.flatnonzero(ii[rowsel] == i)
        if not len(j): continue
        b, T, bs = BARS[a], t[rowsel][j], base[rowsel][j]; e = b.idx(T) - LB; w = e[:, None] + np.arange(-NA + 1, 1)[None]; d1 = lambda c: np.diff(c)[w]; pk = d1(b.c_pk); r = b.r[w]; sd = np.exp(.5 * bs)[:, None]
        q = np.log(d1(b.c_v) + 1); n = np.log(d1(b.c_tr) + 1); m1 = lambda c: np.log(b.win(c, e - 1439, e) + 1)[:, None]
        A[j, 0] = np.clip(np.log(pk + 1e-10) - bs[:, None], -5, 5); A[j, 1] = np.clip(r / sd, -8, 8); A[j, 2] = np.clip(q - m1(b.c_v), -6, 6); A[j, 3] = np.clip(n - m1(b.c_tr), -6, 6)
        M = MIC.get(a)
        if M is not None:
            e = M.end(T, V3.CUT); w = e[:, None] + np.arange(-NB, 0)[None]; g = (w >= 1).all(1) & (e <= M.n); w = np.where(g[:, None], w, 1); c = lambda k: np.diff(M.c[k])[w]
            B[j, 0] = np.where(g[:, None], np.clip(np.log(4 * c("p5") + 1e-10) - bs[:, None], -6, 6), 0); B[j, 1] = np.where(g[:, None], np.clip((M.lc[w] - M.lc[w - 1]) / sd * 2, -8, 8), 0); B[j, 2] = np.where(g[:, None], np.clip(np.log(c("q") + 1) - np.log(M.win("q", e, 5760) + 1)[:, None], -6, 6), 0); B[j, 3] = g[:, None] * 1.
    return A, B


FE = {h: META[str(h)]["fe"] + [c for c in D[h].columns if c.startswith(("m_", "mk_", "se_"))] for h in hmax}; C0 = [c for c in FE[hmax[0]] if not c.startswith(("sT_", "sR", "se_", "d830", "fed"))]
TAB = D[hmax[0]][C0].copy()
for h in hmax:
    for c in FE[h]:
        if c.startswith(("sT_", "se_", "d830", "fed")): TAB[f"{c}|{h}"] = D[h][c].to_numpy()
Y = np.stack([D[h]["_y"].to_numpy() for h in hmax], 1)


class Seq(nn.Module):
    def __init__(s, d, k=32):
        super().__init__(); c = lambda i, o, q=5, st_=1, dl=1: nn.Sequential(nn.Conv1d(i, o, q, stride=st_, dilation=dl, padding=(q - 1) * dl // 2), nn.BatchNorm1d(o), nn.SiLU())
        s.a = nn.Sequential(c(4, k), c(k, k, 5, 2), c(k, k, 5, 2), c(k, k, 5, 2), c(k, k, 5, 2)); s.b = nn.Sequential(c(4, k), c(k, k, 5, 2), c(k, k, 5, 2), c(k, k, 5, 2), c(k, k, 5, 2)); s.t = nn.Sequential(nn.Linear(d, 256), nn.SiLU(), nn.Dropout(.2), nn.Linear(256, 128), nn.SiLU())
        s.o = nn.Sequential(nn.Dropout(.2), nn.Linear(128 + 6 * k, 128), nn.SiLU(), nn.Linear(128, len(hmax)))
    def forward(s, A, B, Z): f = lambda u: torch.cat([u.mean(2), u[:, :, -1], u.amax(2)], 1); return s.o(torch.cat([s.t(Z), f(s.a(A)), f(s.b(B))], 1))


def fit_seq(tr, seed, epochs=8, bs=2048, lr=2e-3):
    torch.manual_seed(seed); Z, sc = V3.design(TAB.loc[tr], list(TAB.columns), ii[tr], 5); m = Seq(Z.shape[1]); opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=1e-3); n = len(tr); steps = epochs * (n // bs + 1); sch = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=lr, total_steps=steps, pct_start=.15); mu = Y[tr].mean(0); yy = torch.from_numpy((Y[tr] - mu).astype("float32")); Zt = torch.from_numpy(Z); pos = np.searchsorted(R0, tr); m.train()
    for e in range(epochs):
        o = np.random.default_rng(seed * 100 + e).permutation(n); tot = 0.
        for k in range(0, n, bs):
            j = np.sort(o[k:k + bs]); q = m(torch.from_numpy(SA[pos[j]].astype("float32")), torch.from_numpy(SB[pos[j]].astype("float32")), Zt[j]); l = nn.functional.huber_loss(q, yy[j], delta=2.); opt.zero_grad(); l.backward(); nn.utils.clip_grad_norm_(m.parameters(), 1.); opt.step(); sch.step(); tot += float(l) * len(j)
        print(f"  h0 epoch {e} loss {tot/n:.4f} {time.time()-t0:.0f}s", flush=True)
    m.eval(); return m, sc, mu


def pred_seq(q, te):
    m, sc, mu = q; Z, _ = V3.design(TAB.loc[te], list(TAB.columns), ii[te], 5, sc); pos = np.searchsorted(R0, te); out = []
    with torch.no_grad():
        for k in range(0, len(te), 8192): out.append(m(torch.from_numpy(SA[pos[k:k + 8192]].astype("float32")), torch.from_numpy(SB[pos[k:k + 8192]].astype("float32")), torch.from_numpy(Z[k:k + 8192])).numpy())
    return np.concatenate(out) + mu


SA, SB = sequences(R0); print("sequences", SA.nbytes // 10**9, "GB", f"{time.time()-t0:.0f}s", flush=True)
res = {h: {} for h in hmax}; dd = []
for f0, f1 in FOLDS:
    hm = max(hmax); tr = np.flatnonzero(use & (t < ts(f0) - 60 * hm - 86400)); te = np.flatnonzero(use & (t >= ts(f0)) & (t < ts(f1) - 60 * hm)); dd.append(t[te] // 86400); q = [fit_seq(tr, s_) for s_ in range(int(os.environ.get("SEEDS", "2")))]; ps = np.mean([pred_seq(v, te) for v in q], 0)
    for j, h in enumerate(hmax):
        X = D[h]; fe = FE[h]; al = np.flatnonzero(ok & (t < ts(f0) - 60 * h - 86400)); r = X["_ret"].to_numpy(); sref = np.exp(.5 * base) * np.sqrt(h); yh = Y[:, j]; nr = rounds_of(h)
        p3 = np.mean([lgb.train({**P, "seed": s_}, lgb.Dataset(X.loc[al, fe], yh[al]), nr).predict(X.loc[te, fe]) for s_ in (1, 2)], 0); Z, sc = V3.design(X.loc[al], fe, ii[al], 5); b_ = yh[al].mean(); pn = np.mean([npred(net(Z, yh[al] - b_, np.ones(len(al)), s_, [384, 192, 96], 16, .2), V3.design(X.loc[te], fe, ii[te], 5, sc)[0]) for s_ in (0, 1)], 0) + b_; p0 = .5 * p3 + .5 * pn
        def put(nme, p): l_ = .5 * (base[te] + p + np.log(h)); c = cal(r[te], l_); res[h].setdefault(nme, []).append(logp(r[te], l_, c, sref[te]))
        put("trees + network", p0); put("sequence network", ps[:, j])
        for w in (.25, .4, .6): put(f"+ sequence, share {w}", (1 - w) * p0 + w * ps[:, j])
        print(f"  h{h} fold {f0} {time.time()-t0:.0f}s", flush=True)
dd = np.concatenate(dd)
for h in hmax:
    b0 = np.concatenate(res[h]["trees + network"])
    for k, v in res[h].items(): d = np.concatenate(v) - b0; s_ = pd.Series(d).groupby(dd).mean(); print(f"  h{h:<5d}{k:28s} x1000 {d.mean()*1000:+.2f} (t {s_.mean()/(s_.std()+1e-12)*np.sqrt(len(s_)):+.1f}) folds " + " ".join(f"{(a_-b_).mean()*1000:+.2f}" for a_, b_ in zip(v, res[h]["trees + network"])), flush=True)
print("done")
