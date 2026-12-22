"""Variance-ratio features (same formulas as synth/lab/final2.py) and the features of the thin-asset corrections
(same formulas as the study table): both from 1-minute closes only, ending three minutes before the round starts."""
import numpy as np, pandas as pd
import clib as L


def _prep(b):
    if not hasattr(b, "c5"):
        cs = lambda v: np.concatenate([[0.0], np.cumsum(np.nan_to_num(v))]); d = lambda y, k: np.concatenate([np.zeros(k), y[k:] - y[:-k]]) ** 2
        b.lcm = pd.Series(b.lc).rolling(5, center=True).median().to_numpy(); m = pd.Series(b.lcm).bfill().ffill().to_numpy()
        b.c5 = cs(d(b.lc, 5) / 5); b.c30 = cs(d(b.lc, 30) / 30); b.cm = cs(d(m, 5) / 3.4)
        b.cz5 = cs((np.concatenate([np.ones(5), m[5:] - m[:-5]]) == 0).astype(float)); b.cz1 = cs((np.concatenate([[1.0], np.diff(b.lc)]) == 0).astype(float)); b.cd5 = cs(d(m, 5))


def vr_features(b, T, x, last):
    _prep(b); e = b.idx(T) - last
    for n, c, ks, sh in (("5", b.c5, (30, 60, 240, 1440, 7200), 0), ("30", b.c30, (240, 1440, 7200), 0), ("m", b.cm, (30, 60, 240, 1440, 7200), 2)):
        for k in ks: x[f"vr{n}_{k}"] = np.clip(L.lg(b.win(c, e - sh - k + 1, e - sh)) - L.lg(b.win(b.c_r2, e - k + 1, e)), -4, 3)


def thin_features(b, T, ls, closed, ac, last):
    """dict of features for one round: share of exactly unchanged prices, recent five-minute variance against the expected one"""
    _prep(b); e = int(b.idx(T)) - last; w = lambda c, k, sh: float(b.win(c, np.array([e - sh - k + 1]), np.array([e - sh]))[0])
    f = {"ls": ls, "closed": closed, "ac": ac}
    for k in (15, 60): f[f"z1_{k}"] = w(b.cz1, k, 0)
    for k in (60, 240): f[f"z5_{k}"] = w(b.cz5, k, 2)
    for k in (30, 60, 240, 1440): f[f"e5_{k}"] = float(np.clip(np.log(w(b.cd5, k, 2) + 1e-10) - 2 * ls, -6, 4))
    return f
