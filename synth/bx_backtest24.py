"""SN50 BX backtest, 24h competition (pots 24h_crypto and 24h_eq), on public data.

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
DAYS = os.environ.get("BX_DAYS", ",".join(f"2026-12-{d:02d}" for d in range(13, 18))).split(",")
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
try:
    cur = rpq("bx_pot_credit/current.parquet")
except Exception:
    cur = None
for pot, G in F.groupby("pot"):
    per = G.groupby("uid").agg(n=("ls", "size"), ex=("ex", "mean")).query("n >= 200").sort_values("ex", ascending=False)
    print(f"\n=== {pot}: keys {len(per)}; excess quantiles", per["ex"].quantile([0.25, 0.5, 0.75, 0.9, 0.95]).round(4).to_dict())
    print("  top 10:", [(int(u), round(x, 4)) for u, x in per["ex"].head(10).items()])
    if cur is not None:
        w = cur[cur["pot"] == pot].set_index("uid")["final_weight"].sort_values(ascending=False).head(8)
        print("  top-weight keys:", [(int(u), round(float(per["ex"].get(u, np.nan)), 4)) for u in w.index])
    T10 = G[G["uid"].isin(per.head(10).index)]
    print("  top10 excess by h:", T10.groupby("h")["ex"].mean().round(4).to_dict(), " by asset:", T10.groupby("asset")["ex"].mean().round(4).to_dict())
    print("  realised z RMS by h:", G.drop_duplicates(["asset", "T", "h"]).groupby("h")["z"].apply(lambda x: float(np.sqrt((x.clip(-6.2, 6.2) ** 2).mean()))).round(3).to_dict(),
          " top10 mean sd by h:", T10.groupby("h")["sd"].mean().round(3).to_dict(),
          " top10 corr(centre,z):", T10.groupby("h").apply(lambda g: float(np.corrcoef(g["mu"], g["z"])[0, 1])).round(3).to_dict())
    globals()["per_" + pot] = per

# ---------- context data ----------
t_end = max(T for _, T in zr) + 120
t_beg = min(T for _, T in zr) - 31 * 86400


def binance(sym):
    out, s = [], t_beg * 1000
    while s < t_end * 1000:
        u = f"{BIN}/api/v3/klines?symbol={sym}&interval=1m&startTime={s}&endTime={t_end * 1000}&limit=1000"
        k = []
        for i in range(5):
            try:
                k = json.load(urllib.request.urlopen(u, timeout=60))
                break
            except Exception:
                time.sleep(2)
        if not k:
            break
        out += [(r[0] // 1000, float(r[4])) for r in k]
        s = k[-1][0] + 60_000
    return pd.Series(dict(out)).sort_index()


closes = {a: binance(s) for a, s in SYM.items()}
hl = rpq("bx_pot_credit/px1m.parquet")
print("px1m assets:", sorted(hl["asset"].unique()))
hl["ts"] = unix(hl["minute_ts"])
for a, g in hl.groupby("asset"):
    if a not in closes:
        closes[a] = pd.Series(g["close"].astype(float).to_numpy(), index=g["ts"].to_numpy()).sort_index()
for a, s in closes.items():
    print("closes", a, len(s), datetime.fromtimestamp(int(s.index[0]), timezone.utc).date())

VOLS = {"hl240": None, "ts15-60-720": (15.0, 60.0, 720.0)}
PARAMS = [(dw, vn, pv) for dw in (False, True) for vn in VOLS for pv in (0.2, 0.45)]
ours = []
t0 = time.time()
for (a, T), zz in sorted(zr.items()):
    if a not in closes:
        continue
    s = closes[a]
    ctx = s[(s.index > T - 30 * 86400) & (s.index <= T - 180)]
    if len(ctx) < 1000:
        continue
    ctx.index = pd.to_datetime(ctx.index, unit="s", utc=True)
    sgm = sig[(a, T)]
    ks = kstar[(a, T)]
    for dw, vn, pv in PARAMS:
        modeling.DOW_SEASON = {86400: dw}
        modeling.TWO_SPEED = {86400: VOLS[vn]} if VOLS[vn] else {}
        modeling.PATH_VOL_SD[86400] = pv
        out = modeling.simulate(a, datetime.fromtimestamp(T, timezone.utc).isoformat(), 300, 86400, 1000, ctx,
                                seed=T % (2**31))
        lp = np.log(np.array(out[2:]))
        for hi, h in enumerate(H):
            sd = sgm * np.sqrt(h / 60)
            r = lp[:, h // 5] - lp[:, 0]
            for sc in SCALES:
                c = np.bincount(kbin(r * sc / sd), minlength=32)
                ours.append((f"{'dow' if dw else 'hod'}_{vn}_pv{pv}", sc, a, T, h, float(np.log((c[ks[hi]] + 0.5) / 1016.0))))
print("simulated in", round(time.time() - t0), "s")
O = pd.DataFrame(ours, columns=["model", "sc", "asset", "T", "h", "ls"]).join(med_row, on=["asset", "T", "h"])
O["ex"] = O["ls"] - O["med"]
O["pot"] = np.where(O["asset"].isin(CRYPTO), "24h_crypto", "24h_eq")
for pot, G in O.groupby("pot"):
    print(f"\n=== our model, {pot}: model | excess at scale 1 | with best scale per horizon | best scales | by h")
    g = G.groupby(["model", "h", "sc"])["ex"].mean().reset_index()
    rows = []
    for mdl, gm in g.groupby("model"):
        s1 = gm[gm["sc"] == 1.0].set_index("h")["ex"]
        bh = gm.loc[gm.groupby("h")["ex"].idxmax()].set_index("h")
        rows.append((mdl, float(s1.mean()), float(bh["ex"].mean()), {int(h): float(x) for h, x in bh["sc"].items()},
                     {int(h): round(float(x), 4) for h, x in bh["ex"].items()}))
    rows.sort(key=lambda r: -r[2])
    for r in rows:
        print(f"  {r[0]:22s} {r[1]:+.4f}  {r[2]:+.4f}  {r[3]}  {r[4]}")
    cur_m = "hod_hl240_pv0.45"
    per = globals()["per_" + pot]
    for label, val in (("current model", float(G[(G["model"] == cur_m) & (G["sc"] == 1.0)]["ex"].mean())), ("best", rows[0][2])):
        print(f"  {label}: excess {val:+.4f}, would rank about {int((per['ex'] > val).sum()) + 1} of {len(per)}")
    bm, bs = rows[0][0], rows[0][3]
    GB = G[(G["model"] == bm) & (G.apply(lambda x: x["sc"] == bs[int(x["h"])], axis=1))]
    print("  best by asset:", GB.groupby("asset")["ex"].mean().round(4).to_dict())
