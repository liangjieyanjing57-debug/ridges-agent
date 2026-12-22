"""Inputs of version 3, shared word for word by training and live use: 15-second blocks from second bars, seasonal level of the
coming window, closure of the US markets, and the small neural network that is averaged with the trees. numpy / pandas only."""
import json
import numpy as np, pandas as pd
import clib as L, elib as E

CUT = 45                      # 15-second blocks end 45 seconds before the start
MAJ = ("BTC", "ETH", "SOL", "XRP")


class Micro:
    """15-second blocks of one coin on a gapless grid; keys: lc log close, r1 / r5 sums of squared 1 s / 5 s returns, p5 range
    variance of 5 s pieces, q quote volume, n trades, tb taker buys"""
    KEYS = ("r1", "r5", "p5", "q", "n", "tb")

    def __init__(s, d):
        t = d["t"].to_numpy("int64"); g = np.arange(int(t[0]), int(t[-1]) + 15, 15)
        if len(g) != len(t): d = d.set_index("t").reindex(g)
        s.t0, s.n = int(g[0]), len(g); lc = pd.Series(d["lc"].to_numpy(float)).ffill().to_numpy(); s.lc = lc; cs = lambda v: np.concatenate([[0.0], np.cumsum(np.nan_to_num(np.asarray(v, float)))])
        s.c = {k: cs(d[k]) for k in s.KEYS}; s.c["r15"] = cs(np.diff(lc, prepend=lc[0]) ** 2); s.c["r60"] = cs((lc - np.concatenate([np.full(4, lc[0]), lc[:-4]])) ** 2 / 4)

    def win(s, k, e, w):
        ok = (e - w >= 0) & (e <= s.n); e_ = np.where(ok, e, min(w, s.n)); return np.where(ok, (s.c[k][e_] - s.c[k][np.maximum(e_ - w, 0)]) / w, np.nan)

    def end(s, T, cut): return (np.asarray(T, "int64") - cut - s.t0) // 15

    def var(s, k, e, w): return L.lg(4 * s.win(k, e, w))      # per minute, log


def blocks(t, high, low, close, qv, trades, tbq):
    """second bars (one row per second, seconds without a bar allowed) -> 15-second blocks; first and last block must be complete"""
    t = np.asarray(t, "int64"); a, b = -(-int(t[0]) // 15) * 15, (int(t[-1]) + 1) // 15 * 15; n = b - a; i = t - a; ok = (i >= 0) & (i < n); i = i[ok]
    f = lambda v, z: (lambda o: (o.__setitem__(i, np.asarray(v, float)[ok]), o)[1])(np.full(n, z)); c = pd.Series(f(close, np.nan)).ffill().bfill().to_numpy(); hi, lo = f(high, np.nan), f(low, np.nan); hi = np.where(np.isfinite(hi), hi, c); lo = np.where(np.isfinite(lo), lo, c)
    lc = np.log(c); r1 = np.diff(lc, prepend=lc[0]); r5 = np.diff(lc[4::5], prepend=lc[0]); p5 = np.log(hi.reshape(-1, 5).max(1) / lo.reshape(-1, 5).min(1)) ** 2 / (4 * np.log(2)); S = lambda x, w: x.reshape(-1, w).sum(1)
    return pd.DataFrame({"t": np.arange(a, b, 15), "lc": lc[14::15], "r1": S(r1 ** 2, 15), "r5": S(r5 ** 2, 3), "p5": S(p5, 3), "q": S(f(qv, 0.), 15), "n": S(f(trades, 0.), 15), "tb": S(f(tbq, 0.), 15)})


def micro_features(a, M, T, base, cut=CUT):
    """a: coin, M: {coin: Micro}, base: log variance per minute of the last day (the trees' reference level)"""
    own = M.get(a); f = {}; T = np.asarray(T, "int64")
    if own is not None:
        e = own.end(T, cut)
        for w in (4, 8, 20, 40, 60, 120, 240, 960):
            for k in ("p5", "r5", "r15"): f[f"m_{k}_{w}"] = own.var(k, e, w) - base
        for w in (4, 20, 60): f[f"m_r1_{w}"] = own.var("r1", e, w) - base
        f["m_ns1"] = own.var("r1", e, 240) - own.var("r15", e, 240); f["m_ns5"] = own.var("r5", e, 240) - own.var("r60", e, 240); f["m_ns5d"] = own.var("r5", e, 5760) - own.var("r60", e, 5760)
        for w in (4, 20, 60): f[f"m_q_{w}"] = np.log((own.win("q", e, w) + 1) / (own.win("q", e, 960) + 1)); f[f"m_n_{w}"] = np.log((own.win("n", e, w) + .1) / (own.win("n", e, 960) + .1)); f[f"m_im_{w}"] = np.abs(2 * own.win("tb", e, w) / np.maximum(own.win("q", e, w), 1e-9) - 1)
        ok = (e - 61 >= 0) & (e <= own.n); e_ = np.where(ok, e, 61); sd = np.exp(.5 * base)
        for w in (2, 4, 20, 60): f[f"m_ar_{w}"] = np.where(ok, np.minimum(np.abs(own.lc[e_ - 1] - own.lc[e_ - 1 - w]) / sd / np.sqrt(w / 4), 12), np.nan)
    for w in (4, 8, 20, 60):                                      # the market as a whole: the same measure in the other large coins
        v = [M[o].var("p5", M[o].end(T, cut), w) - M[o].var("p5", M[o].end(T, cut), 5760) for o in MAJ if o != a and o in M]
        if v: f[f"mk_mean_{w}"] = np.mean(v, 0); f[f"mk_max_{w}"] = np.max(v, 0)
    return {k: np.asarray(v, "float32") for k, v in f.items()}


OTH = ("rv5", "rv15", "rv60", "rv240", "rv2880", "rv10080", "jmp60", "aret60")


def others(a, B, T, last):
    """the same recent measures averaged over the other coins at the same moment. B: {coin: Bars}"""
    T = np.asarray(T, "int64"); R = {k: [] for k in OTH}
    for o, b in B.items():
        if o == a: continue
        e = b.idx(T) - last; b0 = L.lg(b.win(b.c_r2, e - 1439, e))
        for k in (5, 15, 60, 240, 2880, 10080): R[f"rv{k}"].append(L.lg(b.win(b.c_r2, e - k + 1, e)) - b0)
        m = b.win(b.c_abs, e - 59, e); R["jmp60"].append(np.log((m ** 2 + L.EPS) / (b.win(b.c_r2, e - 59, e) + L.EPS))); ok = (e - 60 >= 0) & (e < b.n); e_ = np.where(ok, e, 60); R["aret60"].append(np.where(ok, np.minimum(np.abs(b.lc[e_] - b.lc[e_ - 60]) / np.exp(.5 * b0) / np.sqrt(60), 8), np.nan))
    with np.errstate(all="ignore"): return {f"mx_{k}": np.nanmean(np.stack(v), 0).astype("float32") for k, v in R.items()}


def closure(T, h):
    """(share of the window (T, T+h] inside a closure of the US markets, does it start inside?). A closure runs from 17:00 New York
    on the last trading day (14:00 after an early close) to 18:00 on the evening before the next trading day."""
    T = np.atleast_1d(np.asarray(T, "int64")); lo = int(T.min()) // 60 * 60; g = np.arange(lo, int(T.max()) + 60 * (h + 2), 60); s = E.state(g); q = ((s >= 96) & (s < 144)) | ((s >= 82) & (s < 96)); c = np.concatenate([[0], np.cumsum(q)]); m = (T - lo) // 60
    return (c[m + h + 1] - c[m + 1]) / h, q[m]


# ---- network
CIRC = {"utc_min": (1440, 6), "ny_min": (1440, 6), "dow": (7, 1), "ny_dow": (7, 1), "hh": (48, 6)}; CATS = {"asset": 5, "cls": 4, "grp": 4}


def design(x, fe, ids, nid, stat=None):
    """x: mapping of feature name -> array, ids: number of the asset; inputs scaled and clipped, missing -> 0 with a flag per
    group, clocks as harmonics, classes one-hot. Returns (matrix, scaling)."""
    num = [c for c in fe if c not in CIRC and c not in CATS]; A = np.stack([np.atleast_1d(np.asarray(x[c], "float32")) for c in num], 1)
    if stat is None: m = np.nanmedian(A, 0); stat = (m, np.nanpercentile(np.abs(A - m), 75, axis=0) * 1.5 + 1e-6)
    A = np.clip((A - stat[0]) / stat[1], -5, 5); miss = np.isnan(A); mc = [j for j, c in enumerate(num) if c in ("m_r1_4", "se_w52_ny")]; cols = [np.where(miss, 0, A)] + ([miss[:, mc].astype("float32")] if mc else [])
    for c, (p, K) in CIRC.items():
        if c in fe:
            v0 = np.atleast_1d(np.asarray(x[c], float)); v = v0 / p * 2 * np.pi; cols.append(np.stack([f(k * v) for k in range(1, K + 1) for f in (np.sin, np.cos)], 1).astype("float32"))
            if p == 7: cols.append(np.eye(7, dtype="float32")[v0.astype(int)])
    for c, n in CATS.items():
        if c in fe: cols.append(np.eye(n, dtype="float32")[np.atleast_1d(np.asarray(x[c])).astype(int)])
    cols.append(np.eye(nid, dtype="float32")[np.atleast_1d(np.asarray(ids)).astype(int)]); return np.concatenate(cols, 1).astype("float32"), stat


class Net:
    """average of a few small networks (SiLU layers)"""
    def __init__(s, path):
        z = np.load(path); s.fe = [str(q) for q in z["fe"]]; s.stat = (z["m"], z["s"]); s.nid = int(z["nid"]); s.bias = float(z["bias"]); s.w = [[(z[f"w{i}_{j}"], z[f"b{i}_{j}"]) for j in range(int(z["layers"]))] for i in range(int(z["nets"]))]

    def predict(s, x, ids):
        Z, _ = design(x, s.fe, ids, s.nid, s.stat); out = 0.
        for net in s.w:
            v = Z.astype(float)
            for j, (W, b) in enumerate(net):
                v = v @ W.T + b
                if j < len(net) - 1: v = v / (1 + np.exp(-np.clip(v, -60, 60)))
            out = out + v[:, 0]
        return out / len(s.w) + s.bias


def save_net(path, mods, fe, stat, nid, bias):
    import torch
    lin = [[(q.weight.detach().numpy(), q.bias.detach().numpy()) for q in m if isinstance(q, torch.nn.Linear)] for m in mods]
    np.savez_compressed(path, fe=np.array(fe), m=stat[0], s=stat[1], nid=nid, bias=bias, nets=len(lin), layers=len(lin[0]), **{f"w{i}_{j}": W for i, n in enumerate(lin) for j, (W, b) in enumerate(n)}, **{f"b{i}_{j}": b for i, n in enumerate(lin) for j, (W, b) in enumerate(n)})


# ---- seasonal level of the coming window: how large is it usually against the day before, at this minute of the week?
SEAS = ("se_w26_ny", "se_w52_ny", "se_w26_utc", "se_w52_utc", "se_o26_ny")


def _slots(n, step):
    t = np.asarray(n, "int64") * step; u = pd.to_datetime(t, unit="s", utc=True); o = (u.tz_convert("America/New_York").tz_localize(None).tz_localize("UTC") - u).total_seconds().to_numpy().astype("int64") // step; return o


def seas_matrix(n, i, y, A):
    """slot number n, asset number i, target y -> (matrix slots x assets, first slot)"""
    n0 = int(n.min()); Y = np.full((int(n.max() - n0 + 1), A), np.nan); Y[n - n0, i] = np.clip(y, -3, 3); return Y, n0


def seas_dynamic(n, i, y, A, step, lag=3):
    """for training: averages over the same slot of the week 'lag' to 26 / 52 weeks back (New York clock and UTC clock)"""
    Y, n0 = seas_matrix(n, i, y, A); N = len(Y); Yc = Y - np.nanmean(Y, 0); ym = np.nanmean(Yc, 1); os_ = _slots(np.arange(N) + n0, step); W = 7 * 86400 // step; li = np.arange(N) + os_; l0 = li.min(); back = np.full(li.max() - l0 + 1, -1); back[li - l0] = np.arange(N)
    def at(v, k, ny):
        j = np.arange(N) - k
        if ny: q = li - k - l0; j = np.where(q >= 0, back[np.maximum(q, 0)], -1)
        return np.where((j >= 0)[(...,) + (None,) * (v.ndim - 1)], v[np.maximum(j, 0)], np.nan)
    f = {}
    for nme, ny in (("ny", True), ("utc", False)):
        S = [at(ym, k * W, ny) for k in range(lag, 53)]
        for w in (26, 52): f[f"se_w{w}_{nme}"] = np.nanmean(S[:w - lag + 1], 0)[n - n0]
    f["se_o26_ny"] = np.nanmean([at(Yc, k * W, True) for k in range(lag, 27)], 0)[n - n0, i]; return {k: v.astype("float32") for k, v in f.items()}


def seas_table(n, i, y, A, step, upto):
    """for live use: the same averages as one table per slot of the week, from the last 24 / 50 weeks before slot 'upto'"""
    Y, n0 = seas_matrix(n, i, y, A); Yc = Y - np.nanmean(Y, 0); ym = np.nanmean(Yc, 1); k = np.arange(len(Y)) + n0; W = 7 * 86400 // step; ny = (k + _slots(k, step)) % W; ut = k % W; out = {}
    for w in (26, 52):
        q = (k < upto) & (k >= upto - (w - 2) * W) & np.isfinite(ym)
        for nme, s in (("ny", ny), ("utc", ut)): out[f"se_w{w}_{nme}"] = np.bincount(s[q], ym[q], W) / np.maximum(np.bincount(s[q], minlength=W), 1)
    o = np.zeros((A, W))
    for a in range(A): q = (k < upto) & (k >= upto - 24 * W) & np.isfinite(Yc[:, a]); o[a] = np.bincount(ny[q], Yc[q, a], W) / np.maximum(np.bincount(ny[q], minlength=W), 1)
    out["se_o26_ny"] = o; return out


def seas_lookup(tab, T, i, off, step):
    n = (np.atleast_1d(np.asarray(T, "int64")) - off) // step; W = 7 * 86400 // step; ny = (n + _slots(n, step)) % W; ut = n % W; f = {k: tab[k][ny if k.endswith("ny") else ut] for k in SEAS if k != "se_o26_ny"}; f["se_o26_ny"] = tab["se_o26_ny"][i, ny] if np.ndim(i) == 0 else tab["se_o26_ny"][np.asarray(i), ny]; return {k: np.asarray(v, "float32") for k, v in f.items()}
