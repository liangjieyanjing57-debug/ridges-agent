"""Equity-type assets: market-state calendar, trailing variance profile by state, features from closes only."""
import numpy as np, pandas as pd, sys
sys.path.insert(0, "synth/lab")
import clib as L

FULL = ["2025-12-25", "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19", "2026-07-03",
        "2026-09-07", "2026-11-26", "2026-12-25", "2027-01-01", "2027-01-18"]
EARLY = ["2025-12-24", "2026-11-27", "2026-12-24"]
_d = lambda s: np.array([np.datetime64(x, "D").astype("int64") for x in s])
FULL_D, EARLY_D = _d(FULL), _d(EARLY)


def state(t):
    """Market state of each minute (unix s): 0..47 trading day by New York half hour; 48.. evening of a trading day before a
    closed day; 96.. closed day; 144.. evening of a closed day before a trading day. After an early close (13:00 ET) the
    clock runs as after a normal 16:00 close."""
    ny = pd.to_datetime(np.asarray(t, "int64"), unit="s", utc=True).tz_convert("America/New_York")
    loc = ny.tz_localize(None).to_numpy().astype("datetime64[m]").astype("int64"); day = loc // 1440; mi = loc % 1440
    closed = lambda d: ((d + 3) % 7 >= 5) | np.isin(d, FULL_D)                 # 1970-01-01 was a Thursday
    c0, c1 = closed(day), closed(day + 1)
    mi = np.where(np.isin(day, EARLY_D) & (mi >= 780), np.minimum(mi + 180, 1439), mi); hh = mi // 30
    s = np.where(c0, 96 + hh, hh); s = np.where(~c0 & c1 & (mi >= 960), 48 + hh, s); s = np.where(c0 & ~c1 & (mi >= 1080), 144 + hh, s)
    return s.astype("int64")


class Profile:
    """Trailing mean 1-minute variance per state, as known at the start of each UTC day (complete days only)."""

    def __init__(self, bars, days=28, half=None):
        n = bars.n; self.t = bars.t0 + 60 * np.arange(n); self.b = bars; self.st = state(self.t)
        r2 = bars.r ** 2; day = self.t // 86400; self.d0 = int(day[0]); nd = int(day[-1]) - self.d0 + 2
        # cap single minutes at 60x the trailing level so one jump does not define a state
        roll = pd.Series(r2).rolling(1440 * 5, min_periods=1000).mean().shift(1).to_numpy(); r2 = np.where(np.isfinite(roll), np.minimum(r2, 60 * roll + 1e-9), r2)
        S = np.zeros((nd, 192)); C = np.zeros((nd, 192)); k = (day - self.d0) * 192 + self.st
        S.ravel()[:] = np.bincount(k, r2, nd * 192); C.ravel()[:] = np.bincount(k, None, nd * 192)
        w = lambda A: np.stack([A[max(0, i - days):i].sum(0) if i else np.zeros(192) for i in range(nd)])
        s_, c_ = w(S), w(C); lev = s_.sum(1) / np.maximum(c_.sum(1), 1)
        grp = np.arange(192) // 48                                               # shrink thin states to the state-group mean
        gs = np.stack([s_[:, grp == g].sum(1) for g in range(4)], 1); gc = np.stack([c_[:, grp == g].sum(1) for g in range(4)], 1)
        gm = np.where(gc > 200, gs / np.maximum(gc, 1), np.nan); gm = np.where(np.isfinite(gm), gm, lev[:, None] * np.array([1.2, .6, .12, .5]))
        self.P = (s_ + 45 * gm[:, grp]) / (c_ + 45)

    def window(self, T, a, b):
        """expected mean variance over minutes M+a..M+b for rounds T (a may be negative), with the profile known on T's day"""
        T = np.asarray(T, "int64"); out = np.full(len(T), np.nan); D = T // 86400
        for d in np.unique(D):
            i = np.where(D == d)[0]; j = d - self.d0
            if not 0 <= j < len(self.P): continue
            lo = T[i].min() + 60 * min(a, 0) - 60; tt = np.arange(lo, T[i].max() + 60 * (max(b, 0) + 2), 60)
            c = np.concatenate([[0.0], np.cumsum(self.P[j][state(tt)])]); m = (T[i] - lo) // 60
            out[i] = (c[m + b + 1] - c[m + a]) / (b - a + 1)
        return out


CASH = lambda s: (s >= 19) & (s < 32)


def features(bars, prof, T, h, cls, last=2):
    """closes-only features at forecast time; variance-like ones relative to `base` (last day's level against its profile)"""
    M = bars.idx(T); e = M - last; f = {}; lg = L.lg
    rv = lambda k: lg(bars.win(bars.c_r2, e - k + 1, e)); pf = lambda a, b: lg(prof.window(T, a, b))
    pT = pf(1, h); f["_pT"] = pT                                               # profile-expected level of the scored window
    dev = {}
    for k in (5, 15, 30, 60, 120, 240, 480, 1440, 2880, 7200):
        dev[k] = rv(k) - pf(-last - k + 1, -last) if k <= 2880 else rv(k) - pf(-last - k + 1, -last)
        f[f"dev{k}"] = dev[k]                                                    # recent variance against the profile
    f["_base"] = pT                                                              # target is expressed relative to the profile
    f["lv"] = pf(-last - 1439, -last) - pT                                       # how different is the coming window from the last day
    f["dT_w1"] = lg(bars.win(bars.c_r2, M + 1 - 10080, M + h - 10080)) - pT; f["dT_w2"] = lg(bars.win(bars.c_r2, M + 1 - 20160, M + h - 20160)) - pT
    f["dT_d1"] = lg(bars.win(bars.c_r2, M + 1 - 1440 * (1 if h < 1430 else 2), M + h - 1440 * (1 if h < 1430 else 2))) - pT
    for k in (15, 60, 240, 1440):
        a = bars.win(bars.c_abs, e - k + 1, e); f[f"jmp{k}"] = np.log((a ** 2 + L.EPS) / (bars.win(bars.c_r2, e - k + 1, e) + L.EPS))
    ok = (e - 1440 >= 0) & (M + h < bars.n); e_, M_ = np.where(ok, e, 1440), np.where(ok, M, 1441)
    for k in (5, 60, 240, 1440):
        x = (bars.lc[e_] - bars.lc[e_ - k]) / np.sqrt(np.exp(pf(-last - k + 1, -last)) * k); f[f"ret{k}"] = np.clip(np.where(ok, x, np.nan), -8, 8); f[f"aret{k}"] = np.abs(f[f"ret{k}"])
    z0 = np.abs(bars.r) < 1e-9; cz = np.concatenate([[0], np.cumsum(z0)]); f["zero60"] = bars.win(cz, e - 59, e); f["zero240"] = bars.win(cz, e - 239, e)
    st0 = state(T); f["grp"] = st0 // 48; f["hh"] = st0 % 48; f["cls"] = cls
    f["ny_dow"] = pd.to_datetime(np.asarray(T, "int64"), unit="s", utc=True).tz_convert("America/New_York").dayofweek
    lo = int(np.min(T)); tt = np.arange(lo, int(np.max(T)) + 60 * (h + 2), 60); s = state(tt); m = (np.asarray(T, "int64") - lo) // 60
    for nme, q in (("cash", CASH(s)), ("clo", (s >= 96) & (s < 144)), ("eve", s >= 144)):
        c = np.concatenate([[0], np.cumsum(q)]); f[f"w_{nme}"] = (c[m + h + 1] - c[m + 1]) / h
    f["w_open"] = (lambda c: (c[m + h + 1] - c[m + 1]))(np.concatenate([[0], np.cumsum((s == 19) & (np.roll(s, 1) == 18))]))
    X = pd.DataFrame(f)
    X["_rvT"] = lg(bars.win(bars.c_r2, M + 1, M + h)); X["_ret"] = np.where(ok, bars.lc[np.minimum(M_ + h, bars.n - 1)] - bars.lc[M_], np.nan)
    X["_T"] = np.asarray(T, "int64"); X["_h"] = h
    return X
