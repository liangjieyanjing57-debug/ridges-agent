"""SN50 forecaster, version 3 (2026-12-23). Differences from version 2:
 - expected size = average of trees and a small neural network, trained on fresher inputs: the last minute bar closes one minute
   before the start, and for the coins 15-second blocks from second bars end 45 seconds before the start;
 - seasonal level of the coming window (same minute of the week, last half year and year) as an input;
 - closures of the US markets (weekends, holidays): most are very quiet and a few are not, so windows that lie inside a closure
   get a narrow centre with fat tails instead of the usual near-normal shape.
Everything else as in version 2: settled returns (median of five closes) for thin markets, probability of an unchanged price, tick
grid, sizes around scheduled US releases, exact quantiles instead of random draws. numpy / pandas only."""
import json, os, sys
import numpy as np, pandas as pd
HERE = os.path.dirname(os.path.abspath(__file__))
if __package__:
    from . import clib as L, elib as E, events as EV, vlib as V, v3lib as V3
    from .trees import Forest
else:
    for p in (HERE, os.path.join(HERE, "..", "nf"), os.path.join(HERE, "..", "lab")):
        if p not in sys.path: sys.path.append(p)
    import clib as L, elib as E, events as EV, vlib as V, v3lib as V3
    from trees import Forest
LAST = 2
WIDTH = float(os.environ.get("NF_WIDTH", "0.8"))                       # usual width of the near-normal density, see version 2
_q = lambda f: np.load(next(p for p in (os.path.join(HERE, f), os.path.join(HERE, "..", "nf", f)) if os.path.exists(p)))
QT = {30: _q("q30.npy"), 3: _q("q3.npy")}; QU = (np.arange(len(QT[30])) + .5) / len(QT[30])                    # unit-variance quantiles
CLS = {"XAU": 2, "SP500": 1, "NVDAX": 0, "GOOGLX": 0, "TSLAX": 0, "AAPLX": 0, "WTIOIL": 3, "SPCX": 0}; EQA = list(CLS)
CR = ["BTC", "ETH", "SOL", "XRP", "HYPE"]; HS = {"1h": [5, 15, 30, 60], "24h_crypto": [5, 30, 180, 1440], "24h_eq": [5, 30, 180, 1440]}
A24 = CR + ["XAU", "SP500", "NVDAX", "GOOGLX", "TSLAX", "AAPLX", "WTIOIL", "SPCX"]
off = lambda pot, a: 0 if pot == "1h" else 60 * (A24.index(a) % 5)
# (width, degrees of freedom) by position of the window: "in" = all of it inside a closure of the US markets, "out" = it starts
# inside and contains the reopening; everything else gets the usual width. Learned on out-of-fold errors before December 2026
# (49 weeks for the equity-type markets, 198 weeks for the coins); December was only used to choose between equally good values.
SHAPE = {"24h_eq": {"in": {5: (.9, 3), 30: (1., 3), 180: (.8, 3), 1440: (.8, 3)}, "out": {30: (1.1, 30), 180: (1.1, 30)}},
         "24h_crypto": {"in": {1440: (.8, 3)}, "out": {30: (1.1, 30), 180: (1.1, 30)}},
         "1h": {"out": {15: (1.1, 30), 30: (1.1, 30), 60: (1.1, 30)}}}
# Windows that contain a scheduled US release: 0.9 of the size seen at past releases (before December 2026) instead of the usual
# width. minutes from T to the release (rounded to 15) -> {horizon: multiple of the expected size}
RELEASE = {
    "1h": {"CPI": {0: {5: .95, 15: 1.6, 30: 1.6, 60: 1.25}, 15: {15: 2.3, 30: 2.0, 60: 1.7}, 30: {30: 1.7, 60: 1.7}, 45: {60: 1.55}, 60: {60: 1.35}},
           "NFP": {0: {5: .85, 15: 1.2, 30: 1.2, 60: .9}, 15: {15: 1.65, 30: 1.45, 60: 1.25}, 30: {30: 1.25, 60: 1.25}, 45: {60: 1.2}, 60: {60: 1.1}},
           "FOMC": {-30: {5: 1.1, 15: 1.45, 30: 1.25, 60: 1.2}, 0: {5: 1.35, 15: 1.75, 30: 1.4, 60: 1.5}, 15: {15: 1.5, 30: 1.45, 60: 1.45}, 30: {30: 1.35, 60: 1.2}, 45: {60: 1.15}, 60: {60: 1.1}},
           "PCE": {0: {5: 1.1, 15: 1.1, 30: 1.0, 60: .9}, 15: {15: 1.05, 30: 1.15, 60: 1.0}, 30: {30: .9, 60: 1.0}, 45: {60: .95}}},
    "24h_crypto": {"CPI": {30: {30: 1.7, 180: 1.25}, 90: {180: 1.2}, 150: {180: 1.15}}, "NFP": {30: {30: 1.25}}, "PCE": {30: {30: 1.1, 180: .9}, 90: {180: .9}, 150: {180: .9}},
                   "FOMC": {0: {5: 2.0, 30: 1.2, 180: 1.5}, 60: {180: 1.4}, 120: {180: 1.0}, 180: {180: .9}}},
    "24h_eq": {"CPI": {30: {30: 1.3, 180: .9}, 90: {180: .9}, 150: {180: .9}}, "NFP": {30: {30: 1.1, 180: .9}, 90: {180: .9}, 150: {180: .9}}, "PCE": {30: {30: 1.1, 180: .9}, 90: {180: .9}, 150: {180: .9}},
               "FOMC": {0: {5: 2.3, 30: 1.2, 180: 2.0}, 60: {180: 1.8}, 120: {180: 1.3}, 180: {180: .9}}}}
RELEASES = {"CPI": EV._u(EV.CPI, "08:30"), "NFP": EV._u(EV.NFP, "08:30"), "FOMC": EV.FED, "PCE": EV._u(["2026-12-23"], "08:30")}
TICK = {"BTC": .01, "ETH": .01, "SOL": .01, "XRP": .0001, "HYPE": .001}
_M, _H = {}, {}


def rd(f):
    """a tree file: parsed arrays (.npz) when present, else the LightGBM text file"""
    z = f[:-4] + ".npz"; return Forest.load(z) if os.path.exists(z) else Forest(open(f).read())


def model(pot, root=None):
    if pot not in _M:
        d = os.path.join(root or os.path.join(HERE, "models"), f"m_{pot}"); meta = json.load(open(f"{d}/meta.json")); out = {}
        for h, v in meta.items():
            s = None
            if v["seas"]: z = np.load(f"{d}/seas_{h}.npz"); s = dict(step=int(z["step"]), i=[str(q) for q in z["assets"]], tab={k: z[k].astype(float) for k in V3.SEAS})
            out[int(h)] = dict(v, ms=[rd(f"{d}/h{h}_{i}.txt") for i in range(v["n"])], net=V3.Net(f"{d}/h{h}_net.npz"), mb=rd(f"{d}/h{h}_b.txt") if v["booster"] else None, sea=s)
        _M[pot] = out
    return _M[pot]


def thin_model(root=None):
    if not _H:
        d = os.path.join(root or os.path.join(HERE, "models"), "hl")
        _H.update(meta=json.load(open(f"{d}/meta.json")), p={h: rd(f"{d}/p{h}.txt") for h in (5, 30, 180)}, s=rd(f"{d}/s5.txt"))
    return _H


def features(pot, asset, T, h, m, bars, prof=None, btc=None, dvol=None, mic=None):
    """one row of inputs, the same formulas as in training (synth/lab/final3.py)"""
    Ta = np.array([T], "int64")
    if pot == "24h_eq":
        x = E.features(bars, prof, Ta, h, CLS[asset], last=LAST)
    else:
        x = L.features(bars, Ta, h, btc=None if asset == "BTC" else btc, last=LAST); x["asset"] = CR.index(asset)
        for c in ("BTC", "ETH"):
            lv = ch = np.nan
            if dvol and c in dvol:                          # (t, close) of hourly bars, last complete hour before the forecast
                t, v = dvol[c]; k = int(np.searchsorted(t, T - 3600 - 60 * LAST, side="right")) - 1
                if k >= 24: lv = 2 * np.log(v[k] / 100) - np.log(365 * 1440); ch = lv - (2 * np.log(v[k - 24] / 100) - np.log(365 * 1440))
            x[f"iv_{c}"] = lv - x["_base"]; x[f"iv_{c}_ch"] = ch
    V.vr_features(bars, Ta, x, LAST); x = pd.concat([x, EV.features(Ta, h)], axis=1); more = {}
    if m["cut"]: more.update(V3.micro_features(asset, mic or {}, Ta, x["_base"].to_numpy(), m["cut"]))
    if m["sea"]: s = m["sea"]; more.update(V3.seas_lookup(s["tab"], Ta, s["i"].index(asset), off(pot, asset), s["step"]))
    x = x.iloc[0].to_dict(); x.update({k: float(v[0]) for k, v in more.items()}); return x


def scales(pot, asset, T, bars, prof=None, btc=None, dvol=None, mic=None, root=None):
    """{h: (log sd of the settled log return, nu, probability of an exactly unchanged price)}"""
    out = {}; k = EQA.index(asset) if pot == "24h_eq" else CR.index(asset)
    for h, m in model(pot, root).items():
        x = features(pot, asset, T, h, m, bars, prof, btc, dvol, mic); g = {f: np.array([x.get(f, np.nan)]) for f in m["fe"]}
        p = (1 - m["net_share"]) * np.mean([f.predict_row(x) for f in m["ms"]]) + m["net_share"] * float(m["net"].predict(g, [k])[0])
        ls = .5 * (x["_base"] + p + np.log(h)) + (m["mb"].predict_row(x) if m["mb"] else 0.0) + m["a"]; atom = 0.0
        if pot == "24h_eq" and h <= 180:
            H = thin_model(root); f = V.thin_features(bars, T, ls, float(V3.closure(T, 1)[1][0]), H["meta"]["assets"].index(asset), LAST)
            atom = float(1 / (1 + np.exp(-H["p"][h].predict_row(f)))); ls = ls + (H["s"].predict_row(f) if h == 5 else 0.0)
        out[h] = (ls, m["nu"], atom)
    return out


def shapes(pot, T, hs):
    """{h: (width in units of the expected size, degrees of freedom)}: closures first, then scheduled releases"""
    w = {}
    for h in hs:
        c, st = V3.closure(T, h); c, st = float(c[0]), bool(st[0]); k = "in" if c > .999 else "out" if st else "no" if c == 0 else "to"
        w[h] = SHAPE[pot].get(k, {}).get(h, (WIDTH, 30))
    r = {}
    for n, E_ in RELEASES.items():
        i = np.searchsorted(E_, T - 2700)
        for e in E_[i:i + 2]:
            for h, f in RELEASE[pot][n].get(int(round((e - T) / 900.0)) * 15, {}).items():
                if h in w: r[h] = max(f, r.get(h, 0))
    return {h: (r[h], 30) if h in r else v for h, v in w.items()}


def tick_of(asset, p):
    return TICK.get(asset) or 10.0 ** (np.floor(np.log10(p)) - 4)      # Hyperliquid: five significant figures


def paths(p0, sc, ti, tl, seed, tick, shape):
    """price paths (1000, steps + 1): ranks of a Gaussian random walk mapped to exact quantiles of the sent density at every step;
    log sd, tail shape and the unchanged-price probability are interpolated in log time between the scored horizons"""
    n = 1000; k = tl // ti; hs = np.array(sorted(sc), float); lsd = np.maximum.accumulate(np.array([sc[int(h)][0] + np.log(shape[int(h)][0]) for h in hs]))
    t = np.arange(1, k + 1) * ti / 60.0; lt = np.log(t); s = np.where(t < hs[0], lsd[0] + .5 * np.log(t / hs[0]), np.interp(lt, np.log(hs), lsd))
    s = np.where(t > hs[-1], lsd[-1] + .5 * np.log(t / hs[-1]), s); sd = np.exp(s); var = np.diff(sd ** 2, prepend=0); var = np.maximum(var, 1e-6 * sd ** 2)
    w = np.cumsum(np.random.default_rng(seed).standard_normal((n, k)) * np.sqrt(var), axis=1); u = (np.argsort(np.argsort(w, axis=0), axis=0) + .5) / n
    p0 = np.round(p0 / tick) * tick; f3 = np.interp(lt, np.log(hs), [float(shape[int(h)][1] == 3) for h in hs])              # share of the fat-tailed quantiles
    m0 = 2 * ((1 - f3) * np.interp(.5 * tick / p0 / sd, QT[30], QU) + f3 * np.interp(.5 * tick / p0 / sd, QT[3], QU)) - 1    # share that rounds to "unchanged" by itself
    a = np.interp(lt, np.log(hs), [sc[int(h)][2] for h in hs]); a = np.clip((a - m0) / (1 - m0), 0, .98)                      # extra probability needed
    v = np.where(u < .5 - a / 2, u / (1 - a), np.where(u > .5 + a / 2, (u - a) / (1 - a), .5)); x = ((1 - f3) * np.interp(v, QU, QT[30]) + f3 * np.interp(v, QU, QT[3])) * sd
    return np.column_stack([np.full(n, p0), np.maximum(np.round(p0 * np.exp(np.clip(x, -.7, .7)) / tick), 1) * tick])


def forecast(pot, asset, T, p0, bars, prof=None, btc=None, dvol=None, mic=None, root=None):
    sc = scales(pot, asset, T, bars, prof, btc, dvol, mic, root)
    if not all(np.isfinite(v[0]) and -14 < v[0] < 0 and 0 <= v[2] <= 1 for v in sc.values()): raise ValueError(f"implausible scale {sc}")
    ti, tl = (60, 3600) if pot == "1h" else (300, 86400)
    return paths(p0, sc, ti, tl, (T + sum(map(ord, asset))) % 2**31, tick_of(asset, p0), shapes(pot, T, sorted(sc))), sc
