"""SN50 BX backtest, 24h_eq per asset (deployed model + variants), 24h competition (pots 24h_crypto and 24h_eq), on public data.

Same method as bx_backtest.py: log score of every counted forecast at the realised bin (KT estimator), excess over
the field median per row/horizon; our model run on the same rounds with data up to T - 3 min, a small parameter grid,
and a dispersion scale per horizon. Horizons h5 h30 h180 h1440. Env: BX_DAYS, BINANCE_API_HOST.
"""
import io
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import modeling  # noqa: E402

B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"
DAYS = os.environ.get("BX_DAYS", ",".join(f"2026-12-{d:02d}" for d in range(11, 18))).split(",")
BIN = os.environ.get("BINANCE_API_HOST", "https://data-api.binance.vision")
H = [5, 30, 180, 1440]
EDGES = np.arange(-6.0, 6.0001, 0.4)
CEN = np.concatenate([[-6.2], (EDGES[:-1] + EDGES[1:]) / 2, [6.2]])
SCALES = [0.7, 0.8, 0.9, 1.0, 1.1, 1.2]
CRYPTO = {"BTC", "ETH", "SOL", "XRP", "HYPE"}
SYM = {"BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT", "XRP": "XRPUSDT"}


def rpq(path):
    err = None
    for i in range(3):
        try:
            return pq.read_table(io.BytesIO(urllib.request.urlopen(B + path, timeout=300).read())).to_pandas()
        except Exception as e:
            err = e
            time.sleep(3)
    raise err


def unix(col):
    if np.issubdtype(col.dtype, np.number):
        v = col.astype("int64")
        return v // 1000 if v.median() > 1e11 else v
    return (pd.to_datetime(col, utc=True).astype("int64") // 10**9).astype("int64")


def kbin(z):
    return np.searchsorted(EDGES, z, side="right")


cnt = pd.concat([rpq(f"bx_pot_credit/binned/competition=24h/date={d}/counts.parquet") for d in DAYS], ignore_index=True)
cnt = cnt[~cnt["asset"].isin(CRYPTO)].reset_index(drop=True)
cnt["T"] = unix(cnt["start_time"])
d0 = datetime.fromisoformat(DAYS[0])
d1 = datetime.fromisoformat(DAYS[-1]) + timedelta(days=2, hours=2)
px, t = [], d0
while t <= d1:
    try:
        p = rpq(f"prices/date={t:%Y-%m-%d}/hour={t:%H}/prices.parquet")
        px.append(p[p["competition"].astype(str) == "24h"][["asset", "start_time", "grid_ts", "price"]])
    except Exception as e:
        print("prices miss", t, repr(e)[:60])
    t += timedelta(hours=1)
px = pd.concat(px, ignore_index=True)
px["T"] = unix(px["start_time"])
px["G"] = unix(px["grid_ts"])
P = px.drop_duplicates(["asset", "T", "G"]).set_index(["asset", "T", "G"])["price"].astype(float)
del px
sig = cnt.groupby(["asset", "T"])["sigma"].first()
zr = {}
for (a, T), s in sig.items():
    try:
        p0 = P[(a, T, T)]
        zr[(a, T)] = [np.log(P[(a, T, T + h * 60)] / p0) / (s * np.sqrt(h / 60)) for h in H]
    except KeyError:
        pass
print("counts rows", len(cnt), "rounds", len(sig), "with realised z", len(zr), "assets", sorted(cnt["asset"].unique()))
kstar = {k: kbin(np.array(v)) for k, v in zr.items()}

keyT = list(zip(cnt["asset"], cnt["T"]))
has = np.array([k in kstar for k in keyT])
cnt = cnt[has].reset_index(drop=True)
keyT = [k for k, h_ in zip(keyT, has) if h_]
KS = np.array([kstar[k] for k in keyT])
ZR = np.array([zr[k] for k in keyT])
nn = cnt["n"].to_numpy(dtype=float)
parts = []
for hi, h in enumerate(H):
    Mh = cnt[[f"h{h}_b{b:02d}" for b in range(32)]].to_numpy(dtype=float)
    ls = np.log((Mh[np.arange(len(Mh)), KS[:, hi]] + 0.5) / (nn + 16.0))
    pr = Mh / Mh.sum(1, keepdims=True)
    mu = pr @ CEN
    sd = np.sqrt(np.maximum(pr @ CEN ** 2 - mu ** 2, 1e-9))
    parts.append(pd.DataFrame({"uid": cnt["uid"].to_numpy(), "asset": cnt["asset"].to_numpy(), "T": cnt["T"].to_numpy(),
                               "h": h, "ls": ls, "sd": sd, "mu": mu, "z": ZR[:, hi]}))
F = pd.concat(parts, ignore_index=True)
F["pot"] = np.where(F["asset"].isin(CRYPTO), "24h_crypto", "24h_eq")
F["med"] = F.groupby(["asset", "T", "h"])["ls"].transform("median")
F["ex"] = F["ls"] - F["med"]
med_row = F.groupby(["asset", "T", "h"])["med"].first()

EQ = sorted(F["asset"].unique())
per = F.groupby("uid").agg(n=("ls", "size"), ex=("ex", "mean")).query("n >= 200").sort_values("ex", ascending=False)
top10 = list(per.head(10).index)
T10 = F[F["uid"].isin(top10)]


def session(T):
    d = datetime.fromtimestamp(T, timezone.utc)
    if d.weekday() >= 5:
        return "weekend"
    m = d.hour * 60 + d.minute
    return "us_open" if 14 * 60 + 30 <= m < 21 * 60 else "off_hours"


F["sess"] = F["T"].map(session)
T10 = T10.assign(sess=T10["T"].map(session))
print("field top10 excess by asset x h:")
print(T10.groupby(["asset", "h"])["ex"].mean().unstack().round(4).to_string())
print("top10 forecast sd by asset x h:")
print(T10.groupby(["asset", "h"])["sd"].mean().unstack().round(3).to_string())
RZ = F.drop_duplicates(["asset", "T", "h"])
print("realised z RMS by asset x h:")
print(RZ.groupby(["asset", "h"])["z"].apply(lambda x: float(np.sqrt((x.clip(-6.2, 6.2) ** 2).mean()))).unstack().round(3).to_string())
print("realised z RMS by session x h:")
print(RZ.groupby(["sess", "h"])["z"].apply(lambda x: float(np.sqrt((x.clip(-6.2, 6.2) ** 2).mean()))).unstack().round(3).to_string())

# ---------- context ----------
t_end = max(T for _, T in zr) + 120
t_beg = min(T for _, T in zr) - 31 * 86400
hl = rpq("bx_pot_credit/px1m.parquet")
hl["ts"] = unix(hl["minute_ts"])
closes = {a: pd.Series(g["close"].astype(float).to_numpy(), index=g["ts"].to_numpy()).sort_index() for a, g in hl.groupby("asset")}
SC = [0.6, 0.8, 0.9, 1.0, 1.15]
DEP = {5: 0.9, 30: 1.0, 180: 1.0, 1440: 1.0}
grids = {}
for a_, s_ in closes.items():
    s_ = s_[~s_.index.duplicated()]
    t_min, t_max = int(s_.index[0]) // 60 * 60, int(s_.index[-1]) // 60 * 60
    g = s_.reindex(np.arange(t_min, t_max + 60, 60)).ffill()
    grids[a_] = (t_min, np.log(g.to_numpy(dtype=float)))


def analog(a, T, rng, n=1000, weeks=4, win_h=3, scale=True):
    t_min, arr = grids[a]
    iT = (T - 180 - t_min) // 60
    d1 = np.diff(arr[max(iT - 360, 1):iT + 1])
    sd_now = np.nanstd(d1) if d1.size > 100 else np.nan
    paths = []
    for w in range(1, weeks + 1):
        for k in range(-win_h * 12, win_h * 12 + 1):
            st = T - w * 7 * 86400 + k * 300
            i0 = (st - t_min) // 60
            if i0 < 361 or st + 86400 > T - 180 or i0 + 1441 > arr.size:
                continue
            p = arr[i0:i0 + 1441:5] - arr[i0]
            if not np.all(np.isfinite(p)):
                continue
            if scale and np.isfinite(sd_now):
                sd0 = np.nanstd(np.diff(arr[i0 - 360:i0 + 1]))
                if sd0 > 0:
                    p = p * float(np.clip(sd_now / sd0, 0.5, 2.0))
            paths.append(p)
    if len(paths) < 20:
        return None
    P = np.array(paths)
    return P[rng.integers(0, len(P), size=n)]


modeling.HSCALE_EQ_24H = [(0, 1.0), (1460, 1.0)]
ours = []
t0 = time.time()
for (a, T), zz in sorted(zr.items()):
    if a not in closes:
        continue
    s_ = closes[a]
    ctx = s_[(s_.index > T - 30 * 86400) & (s_.index <= T - 180)]
    if len(ctx) < 1000:
        continue
    ctx = ctx.copy()
    ctx.index = pd.to_datetime(ctx.index, unit="s", utc=True)
    sgm = sig[(a, T)]
    ks = kstar[(a, T)]
    out = modeling.simulate(a, datetime.fromtimestamp(T, timezone.utc).isoformat(), 300, 86400, 1000, ctx, seed=T % (2**31))
    lp = np.log(np.array(out[2:]))
    lp = lp - lp[:, [0]]
    rng = np.random.default_rng(T % (2**31))
    an_s = analog(a, T, rng, scale=True)
    an_n = analog(a, T, rng, scale=False)
    V = {"deployed": lp}
    if an_s is not None:
        V["analog_scaled"] = an_s
        V["analog_raw"] = an_n
        V["blend50"] = np.concatenate([lp[:500], an_s[:500]])
        V["blend25"] = np.concatenate([lp[:750], an_s[:250]])
    for vn, L in V.items():
        for hi, h in enumerate(H):
            sd = sgm * np.sqrt(h / 60)
            r = L[:, h // 5] / sd
            for sc in SC:
                c = np.bincount(kbin(r * sc), minlength=32)
                ours.append((vn, sc, a, T, h, session(T), float(np.log((c[ks[hi]] + 0.5) / 1016.0))))
print("simulated in", round(time.time() - t0), "s")
O = pd.DataFrame(ours, columns=["var", "sc", "asset", "T", "h", "sess", "ls"]).join(med_row, on=["asset", "T", "h"])
O["ex"] = O["ls"] - O["med"]
both = O.groupby(["asset", "T"])["var"].nunique()
keep = both[both == both.max()].index
O = O.set_index(["asset", "T"]).loc[keep].reset_index()
print("rounds with every variant:", len(keep))
OD = O[O.apply(lambda x: x["sc"] == DEP[int(x["h"])], axis=1)]
print("\nmean excess at deployed scales, by variant x session:")
print(OD.groupby(["var", "sess"])["ex"].mean().unstack().round(4).to_string())
print("overall:", OD.groupby("var")["ex"].mean().round(4).to_dict())
print("by variant x asset:")
print(OD.groupby(["var", "asset"])["ex"].mean().unstack().round(4).to_string())
print("\nbest single scale per (variant, session, h):")
g = O.groupby(["var", "sess", "h", "sc"])["ex"].mean()
best = g.groupby(["var", "sess", "h"]).agg(["max", "idxmax"])
best["sc"] = best["idxmax"].map(lambda t: t[-1])
print(best[["max", "sc"]].round(4).to_string())
# combined rule: deployed on weekdays, best variant on weekends
for wv in ("analog_scaled", "analog_raw", "blend50"):
    X = pd.concat([OD[(OD["var"] == "deployed") & (OD["sess"] != "weekend")], OD[(OD["var"] == wv) & (OD["sess"] == "weekend")]])
    print(f"rule deployed-weekdays + {wv}-weekends: {X['ex'].mean():+.4f}")
per = F.groupby("uid").agg(n=("ls", "size"), ex=("ex", "mean")).query("n >= 200")
for vn, x in OD.groupby("var")["ex"].mean().items():
    print(f"  {vn}: would rank about {int((per['ex'] > x).sum()) + 1} of {len(per)}")
