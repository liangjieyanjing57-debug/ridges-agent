"""New SN50 forecaster (2026-12-22): scale from gradient-boosted trees trained on long 1-minute history, Student-t shape,
1000 paths whose values at every step are exact quantiles of the forecast distribution (no sampling noise).

forecast(pot, asset, T, bars, prof, btc, dvol, p0) -> array (1000, steps + 1) of prices. Feature code is shared with training
(clib / elib / events). Inputs end at the candle opening three minutes before T (last = 3)."""
import json, os, sys
import numpy as np, pandas as pd
HERE = os.path.dirname(os.path.abspath(__file__))
for p in (HERE, os.path.join(HERE, "..", "lab")):
    if p not in sys.path: sys.path.insert(0, p)
import clib as L, elib as E, events as EV
from trees import Forest
LAST = 3
# Shape of what is sent. The trees give our estimate of the scale; the payment rule rewards what a forecast adds to a blend of
# ~200 others, and the blend builds fat tails by itself, so a near-normal density (t with 30 degrees of freedom) at 0.8 of the
# estimated standard deviation is sent instead of the best stand-alone (fat-tailed) density. Study: 2026-12-22, December blocks.
WIDTH = float(os.environ.get("NF_WIDTH", "0.8")); Z = np.load(os.path.join(HERE, "z30.npy"))
CLS = {"XAU": 2, "SP500": 1, "NVDAX": 0, "GOOGLX": 0, "TSLAX": 0, "AAPLX": 0, "WTIOIL": 3, "SPCX": 0}
CR = ["BTC", "ETH", "SOL", "XRP", "HYPE"]; HS = {"1h": [5, 15, 30, 60], "24h_crypto": [5, 30, 180, 1440], "24h_eq": [5, 30, 180, 1440]}
_M = {}


def model(pot, root=None):
    if pot not in _M:
        d = os.path.join(root or os.path.join(HERE, "models"), f"m_{pot}"); meta = json.load(open(f"{d}/meta.json")); out = {}
        rd = lambda f: Forest(open(f"{d}/{f}").read())
        for h, v in meta.items(): out[int(h)] = dict(v, ms=[rd(f"h{h}_{i}.txt") for i in range(v["n"])], mb=rd(f"h{h}_b.txt") if v["booster"] else None)
        _M[pot] = out
    return _M[pot]


def features(pot, asset, T, h, bars, prof=None, btc=None, dvol=None):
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
    return pd.concat([x, EV.features(Ta, h)], axis=1).iloc[0].to_dict()


def scales(pot, asset, T, bars, prof=None, btc=None, dvol=None, root=None):
    """{h: (log sd of the log return, nu)}"""
    out = {}
    for h, m in model(pot, root).items():
        x = features(pot, asset, T, h, bars, prof, btc, dvol); p = np.mean([f.predict_row(x) for f in m["ms"]])
        out[h] = (.5 * (x["_base"] + p + np.log(h)) + (m["mb"].predict_row(x) if m["mb"] else 0.0) + m["a"], m["nu"])
    return out


def paths(sc, ti, tl, seed, width=None):
    """log-return paths (1000, steps+1): ranks of a Gaussian random walk mapped to exact quantiles of the sent density at every
    step; log sd is interpolated in log time between the scored horizons"""
    n = len(Z); k = tl // ti; hs = np.array(sorted(sc), float); lsd = np.maximum.accumulate(np.array([sc[int(h)][0] for h in hs])) + np.log(WIDTH if width is None else width)
    t = np.arange(1, k + 1) * ti / 60.0; s = np.where(t < hs[0], lsd[0] + .5 * np.log(t / hs[0]), np.interp(np.log(t), np.log(hs), lsd))
    s = np.where(t > hs[-1], lsd[-1] + .5 * np.log(t / hs[-1]), s); var = np.diff(np.exp(2 * s), prepend=0); var = np.maximum(var, 1e-6 * np.exp(2 * s))
    w = np.cumsum(np.random.default_rng(seed).standard_normal((n, k)) * np.sqrt(var), axis=1); r = np.argsort(np.argsort(w, axis=0), axis=0)
    return np.column_stack([np.zeros(n), Z[r] * np.exp(s)])


def forecast(pot, asset, T, p0, bars, prof=None, btc=None, dvol=None, root=None):
    sc = scales(pot, asset, T, bars, prof, btc, dvol, root)
    if not all(np.isfinite(v[0]) and -14 < v[0] < 0 for v in sc.values()): raise ValueError(f"implausible scale {sc}")
    ti, tl = (60, 3600) if pot == "1h" else (300, 86400)
    return p0 * np.exp(paths(sc, ti, tl, seed=(T + sum(map(ord, asset))) % 2**31)), sc
