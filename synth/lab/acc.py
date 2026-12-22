"""Accuracy sprint: do fresher and more precise inputs improve the expected size? Paired walk-forward test before December.
Variants differ only in the inputs: how many minutes before the start the data end (LAST), and 15-second blocks built from
public second-by-second bars that end CUT seconds before the start."""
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


class Micro:
    """15-second blocks of one asset; windows end CUT seconds before the start"""
    W = (4, 8, 20, 40, 60, 120, 240, 960)
    def __init__(s, a):
        d = pd.read_parquet(f"micro/{a}.parquet"); g = np.arange(int(d["t"].iloc[0]), int(d["t"].iloc[-1]) + 15, 15); d = d.set_index("t").reindex(g); s.t0, s.n = int(g[0]), len(g); lc = d["lc"].ffill().to_numpy(float); s.lc = lc
        cs = lambda v: np.concatenate([[0.0], np.cumsum(np.nan_to_num(np.asarray(v, float)))]); s.c = {k: cs(d[k]) for k in ("r1", "r5", "p5", "q", "n", "tb")}; s.c["r15"] = cs(np.diff(lc, prepend=lc[0]) ** 2); s.c["r60"] = cs(((lc - np.concatenate([np.full(4, lc[0]), lc[:-4]])) ** 2) / 4)
    def win(s, k, e, w):
        ok = (e - w >= 0) & (e <= s.n); e_ = np.where(ok, e, w); return np.where(ok, (s.c[k][e_] - s.c[k][e_ - w]) / w, np.nan)
    def end(s, T, cut): return (np.asarray(T, "int64") - cut - s.t0) // 15
    def var(s, k, e, w): return L.lg(4 * s.win(k, e, w))          # per minute, log


def micro_features(a, T, x, cut, hype=False):
    base = x["_base"].to_numpy(); own = MIC.get(a) if a != "HYPE" or hype else None; f = {}
    if own is not None:
        e = own.end(T, cut)
        for w in own.W:
            for k in ("p5", "r5", "r15"): f[f"m_{k}_{w}"] = own.var(k, e, w) - base
        for w in (4, 20, 60): f[f"m_r1_{w}"] = own.var("r1", e, w) - base
        f["m_ns1"] = own.var("r1", e, 240) - own.var("r15", e, 240); f["m_ns5"] = own.var("r5", e, 240) - own.var("r60", e, 240); f["m_ns5d"] = own.var("r5", e, 5760) - own.var("r60", e, 5760)
        for w in (4, 20, 60): f[f"m_q_{w}"] = np.log((own.win("q", e, w) + 1) / (own.win("q", e, 960) + 1)); f[f"m_n_{w}"] = np.log((own.win("n", e, w) + .1) / (own.win("n", e, 960) + .1)); f[f"m_im_{w}"] = np.abs(2 * own.win("tb", e, w) / np.maximum(own.win("q", e, w), 1e-9) - 1)
        ok = (e - 61 >= 0) & (e <= own.n); e_ = np.where(ok, e, 61); sd = np.exp(.5 * base)
        for w in (2, 4, 20, 60): f[f"m_ar_{w}"] = np.where(ok, np.minimum(np.abs(own.lc[e_ - 1] - own.lc[e_ - 1 - w]) / sd / np.sqrt(w / 4), 12), np.nan)
    for w in (4, 8, 20, 60):                                      # the market as a whole: same measure in the other coins
        v = []
        for o, q in MIC.items():
            if o != a and o != "HYPE": e = q.end(T, cut); v.append(q.var("p5", e, w) - q.var("p5", e, 5760))
        f[f"mk_mean_{w}"] = np.mean(v, 0); f[f"mk_max_{w}"] = np.max(v, 0)
    for k, v in f.items(): x[k] = np.asarray(v, "float32")


class _Q: pass


def activity(a, T, x, last):
    """number of trades and traded value of the last minutes against what is usual in the same market state (28 days)"""
    if a not in ACT:
        d = RAW[a]; out = {}
        for n, v in (("tr", d["trades"].to_numpy(float)), ("vo", d["volume"].to_numpy(float) * d["close"].to_numpy(float))):
            q = _Q(); q.t0, q.n, q.r = int(d["t"].iloc[0]), len(d), np.sqrt(v + .2 if n == "tr" else v + 100.); c = np.concatenate([[0.], np.cumsum(q.r ** 2)]); out[n] = (E.Profile(q), c)
        ACT[a] = out
    b = BARS[a]; e = b.idx(T) - last
    for n, (p, c) in ACT[a].items():
        for k in (5, 15, 60, 240): x[f"ac_{n}{k}"] = np.clip(np.log(b.win(c, e - k + 1, e)) - np.log(p.window(T, -last - k + 1, -last)), -6, 6).astype("float32")


ACT = {}


def market(X, step):
    """the same recent measures averaged over the other assets of the pot at the same moment (stocks: over the other stocks too)"""
    C = ["dev5", "dev15", "dev60", "dev240", "dev1440", "dev7200", "aret60"] if EQ else ["rv5", "rv15", "rv60", "rv240", "rv2880", "rv10080", "jmp60", "aret60"]; i = X["_i"].to_numpy(); o = np.array([off(a) for a in ASSETS])[i]; n = (X["_T"].to_numpy() - o) // step; n = n - n.min(); A = len(ASSETS); co = np.array([cls(a) for a in ASSETS])
    for c in C:
        M = np.full((n.max() + 1, A), np.nan, "float32"); M[n, i] = X[c].to_numpy("float32"); f = np.isfinite(M); S, K = np.where(f, M, 0).sum(1), f.sum(1); own = np.where(np.isfinite(X[c]), X[c], 0); k = np.isfinite(X[c]).to_numpy() * 1; X[f"mx_{c}"] = ((S[n] - own) / np.maximum(K[n] - k, 1)).astype("float32")
        if EQ:
            for g_ in np.unique(co): q = co == g_; Sg, Kg = np.where(f[:, q], M[:, q], 0).sum(1), f[:, q].sum(1); j = co[i] == g_; X.loc[j, f"mg_{c}"] = ((Sg[n[j]] - own[j]) / np.maximum(Kg[n[j]] - k[j], 1)).astype("float32")


def seasonal(X, y, h, step, lag=1):
    """how large is this window usually against the day before, at this minute of the week (26 weeks, 8 weeks, all coins together)
    and at this time of day (last 20 days of the same type)? New York clock and UTC clock. Uses only windows that are over."""
    t, i = X["_T"].to_numpy(), X["_i"].to_numpy(); o = np.array([off(a) for a in ASSETS])[i]; n = (t - o) // step; n0 = n.min(); N = int(n.max() - n0 + 1); A = len(ASSETS); Y = np.full((N, A), np.nan); Y[n - n0, i] = np.clip(y, -3, 3)
    lev = np.nanmean(Y, 0); Yc = Y - lev; ym = np.nanmean(Yc, 1); tt = (np.arange(N) + n0) * step; loc = pd.to_datetime(tt, unit="s", utc=True).tz_convert("America/New_York"); os_ = (loc.tz_localize(None).tz_localize("UTC") - pd.to_datetime(tt, unit="s", utc=True)).total_seconds().to_numpy().astype("int64") // step
    W, Q = 7 * 86400 // step, 86400 // step; li = np.arange(N) + os_; l0 = li.min(); back = np.full(li.max() - l0 + 1, -1); back[li - l0] = np.arange(N); f = {}
    def at(v, k, ny):
        j = np.arange(N) - k
        if ny: q = li - k - l0; j = np.where(q >= 0, back[np.maximum(q, 0)], -1)
        return np.where((j >= 0)[(...,) + (None,) * (v.ndim - 1)], v[np.maximum(j, 0)], np.nan)
    for nme, ny in (("ny", True), ("utc", False)):
        S = [at(ym, k * W, ny) for k in range(lag, 53)]
        for w in (8, 26, 52): f[f"se_w{w}_{nme}"] = np.nanmean(S[:w], 0)
    So = [at(Yc, k * W, True) for k in range(lag, 27)]; own = np.nanmean(So, 0)
    we = (((li % W) * step // 60 + 3 * 1440) % 10080) >= 5 * 1440; dl = 1 if h < 1430 else 2       # day type by New York clock (1970-01-01 was a Thursday)
    D = [at(np.where(np.isfinite(ym), ym, np.nan), k * Q, True) for k in range(dl, 29)]; T_ = [at(we.astype(float), k * Q, True) for k in range(dl, 29)]; same = [np.where(q == we, d, np.nan) for d, q in zip(D, T_)]; f["se_d28_ny"] = np.nanmean(same, 0)
    for k, v in f.items(): X[k] = v[n - n0].astype("float32")
    X["se_o26_ny"] = own[n - n0, i].astype("float32")


HS = [int(q) for q in os.environ.get("ACC_H", ",".join(map(str, HS))).split(",")]
VAR = json.loads(os.environ["ACC_VARIANTS"])          # {"name": {"last": 2, "cut": 45, "drop": "prefix"}}
MIC = {a: Micro(a) for a in CR if os.path.exists(f"micro/{a}.parquet")} if any("cut" in v for v in VAR.values()) else {}; print("micro", {a: (q.n, str(pd.Timestamp(q.t0, unit="s"))[:10]) for a, q in MIC.items()}, f"{time.time()-t0:.0f}s", flush=True)
if os.environ.get("MORE") == "1":
    for a in ASSETS: q = PROF[a].P[-1]; print(f"  h0 profile {a:7s} cash/closed {q[20:32].mean()/q[96:144].mean():6.1f}  cash/night {q[20:32].mean()/q[2:8].mean():5.1f} bars {BARS[a].n}")
FOLDS = [("2026-06-01", "2026-09-01"), ("2026-09-01", "2026-12-01")] if not EQ else [("2026-09-15", "2026-10-22"), ("2026-10-22", "2026-12-01")]
for h in HS:
    res = {}; nr = rounds_of(h); fe0 = META[str(h)]["fe"]
    for nme, v in VAR.items():
        X = []
        for i, a in enumerate(ASSETS):
            b = BARS[a]; st = 600 if EQ and h <= 30 else step; T = np.arange(((b.t0 + warm) // st + 1) * st + off(a), min(b.t0 + 60 * (b.n - 1), V2 - 60 * h), st)
            x = build(a, b, PROF.get(a), T, h, cls(a), i, v.get("last", 3))
            if v.get("act"): activity(a, T, x, v.get("last", 3))
            if v.get("oth"):
                for k_, v_ in V3.others(a, {q: BARS[q] for q in (CR if not EQ else list(MAIN))}, T, v.get("last", 3)).items(): x[k_] = v_
            if "cut" in v: micro_features(a, T, x, v["cut"], bool(v.get("hype")))
            x["_main"] = (a in MAIN) if EQ else True; x["_i"] = i; X.append(x)
        X = pd.concat(X, ignore_index=True); r = X["_ret"].to_numpy(); t = X["_T"].to_numpy(); base = X["_base"].to_numpy(); mn = X["_main"].to_numpy(bool); w0 = np.where(mn, 1., .5)
        y = (X["_rvT"] - X["_base"]).to_numpy()
        if v.get("tgt"):
            y2 = np.full(len(y), np.nan)
            for i, a in enumerate(ASSETS):
                if a in MIC and a != "HYPE": q = MIC[a]; j = np.flatnonzero(X["_i"].to_numpy() == i); e = (t[j] + 60 + 60 * h - q.t0) // 15; y2[j] = L.lg(4 * q.win("r5" if v["tgt"] != "p5" else "p5", e, 4 * h)) - base[j]; ok_ = np.isfinite(y2[j]) & np.isfinite(y[j]) & (np.abs(y[j]) < 8); y2[j] += np.median(y[j][ok_] - y2[j][ok_])
            y = np.where(np.isfinite(y2) & np.isfinite(y), v.get("mix", 1.) * y2 + (1 - v.get("mix", 1.)) * y, y)
        g = np.isfinite(y) & np.isfinite(r) & np.isfinite(X["dev2880" if EQ else "rv40320"].to_numpy()); emb = 60 * h + (7200 if EQ else 86400)
        if v.get("mkt"): market(X, 600 if EQ and h <= 30 else step)
        if v.get("seas"): seasonal(X, np.where(g, y, np.nan), h, 600 if EQ and h <= 30 else step, int(v.get("slag", 1)))
        if "g0" not in res: res["g0"] = pd.DataFrame({"i": X["_i"], "t": t, "sref": np.exp(.5 * base) * np.sqrt(h)}); G0 = g.copy(); G0S = res["g0"]["sref"].to_numpy()
        fe = fe0 + [c for c in X.columns if c.startswith(("m_", "mk_", "se_", "ac_", "mx_", "mg_")) and not any(c.startswith(q) for q in v.get("drop", "").split(",") if q)]
        for f0, f1 in FOLDS:
            AL = G0 & g & (t < ts(f0) - emb) & (t >= ts(v.get("tmin", "2015-01-01"))) & (X["_i"].to_numpy() < int(v.get("assets", 999))); w0 = np.where(mn, 1., np.where(X["_i"].to_numpy() < 18, .5, v.get("wmore", .5))); TE = G0 & mn & (t >= ts(f0)) & (t < ts(f1) - 60 * h); p = 0
            for sd_ in range(int(v.get("seeds", 1))):
                m = lgb.train({**P, "seed": sd_ + 1, **v.get("lgb", {})}, lgb.Dataset(X.loc[AL, fe], y[AL], weight=w0[AL]), int(nr * v.get("rounds", 1))); p = p + m.predict(X.loc[TE, fe]) / int(v.get("seeds", 1))
            l_ = .5 * (base[TE] + p + np.log(h)); c = cal(r[TE], l_); res.setdefault(nme, []).append(logp(r[TE], l_, c, G0S[TE])); D_ = t[TE] // 86400; res.setdefault("_d", {})[f0] = (D_, X["_i"].to_numpy()[TE])
        b0 = list(VAR)[0]
        if nme != b0:
            d = np.concatenate([a_ - b_ for a_, b_ in zip(res[nme], res[b0])]); dd = np.concatenate([res["_d"][f0][0] for f0, _ in FOLDS]); ii = np.concatenate([res["_d"][f0][1] for f0, _ in FOLDS]); s_ = pd.Series(d).groupby(dd).mean(); big = np.argsort(-m.feature_importance("gain"))[:6]
            print(f"  h{h:<5d}{nme:26s} vs {b0}: x1000 {d.mean()*1000:+.2f} (t {s_.mean()/s_.std()*np.sqrt(len(s_)):+.1f}) folds " + " ".join(f"{(a_-b_).mean()*1000:+.2f}" for a_, b_ in zip(res[nme], res[b0])) + " | " + " ".join(f"{ASSETS[k]} {d[ii==k].mean()*1000:+.1f}" for k in np.unique(ii)) + f" | top {[fe[k] for k in big]} {time.time()-t0:.0f}s", flush=True)
        else: print(f"  h{h:<5d}{nme:26s} base, rows {len(np.concatenate(res[nme]))}, mean {np.concatenate(res[nme]).mean():+.4f} {time.time()-t0:.0f}s", flush=True)
print("done")
