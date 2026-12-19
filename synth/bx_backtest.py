"""SN50 BX backtest on public data (1h competition): where do we lose against the field, by asset and horizon?

For every counted forecast of the chosen UTC days (bx_pot_credit/binned counts, the exact counts the scorer uses):
  log score ls = log((c[k*] + 1/2) / (n + 16)) at the realised bin k* of each horizon (llm.txt 4.1-4.2),
  excess = ls - median ls of all keys on that row/horizon.
Our model (synth/modeling.py) is run on the same rounds with data up to T - 3 min, plus diagnostics:
  - dispersion scale s on the standardised returns (s < 1 = our forecast too wide),
  - Hyperliquid settlement (median of the 1-minute closes in [t-2, t+2]) applied to our paths for HYPE.
Public data only (S3 bucket + Binance public klines). Env: BX_DAYS (comma list), BINANCE_API_HOST.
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
H = [5, 15, 30, 60]
EDGES = np.arange(-6.0, 6.0001, 0.4)
SCALES = [0.85, 0.9, 0.95, 1.0, 1.05, 1.1, 1.2]
OUR_UID = 18
pd.set_option("display.width", 250)
pd.set_option("display.max_columns", 30)


def rpq(path):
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


def ls_from_counts(c, n, k):
    return np.log((c[k] + 0.5) / (n + 16.0))


# ---------- field: counts + realised prices ----------
cnt, px = [], []
for d in DAYS:
    c = rpq(f"bx_pot_credit/binned/competition=1h/date={d}/counts.parquet")
    cnt.append(c)
    d0 = datetime.fromisoformat(d)
    for hh in range(26):
        t = d0 + timedelta(hours=hh)
        try:
            p = rpq(f"prices/date={t:%Y-%m-%d}/hour={t:%H}/prices.parquet")
            px.append(p[p["competition"].astype(str) == "1h"])
        except Exception as e:
            print("prices miss", t, repr(e)[:80])
cnt = pd.concat(cnt, ignore_index=True)
px = pd.concat(px, ignore_index=True)
print("counts rows", len(cnt), "cols", list(cnt.columns)[:12], "prices rows", len(px), list(px.columns))
cnt["T"] = unix(cnt["start_time"])
px["T"] = unix(px["start_time"])
px["G"] = unix(px["grid_ts"])
P = px.drop_duplicates(["asset", "T", "G"]).set_index(["asset", "T", "G"])["price"].astype(float)
sig = cnt.groupby(["asset", "T"])["sigma"].first()
rounds = sig.reset_index()
zr = {}
for a, T, s in rounds.itertuples(index=False):
    try:
        p0 = P[(a, T, T)]
        zr[(a, T)] = [np.log(P[(a, T, T + h * 60)] / p0) / (s * np.sqrt(h / 60)) for h in H]
    except KeyError:
        pass
print("rounds", len(rounds), "with realised z", len(zr))
kstar = {k: kbin(np.array(v)) for k, v in zr.items()}

cols = [[f"h{h}_b{b:02d}" for b in range(32)] for h in H]
CEN = np.concatenate([[-6.2], (EDGES[:-1] + EDGES[1:]) / 2, [6.2]])
keyT = list(zip(cnt["asset"], cnt["T"]))
has = np.array([k in kstar for k in keyT])
cnt = cnt[has].reset_index(drop=True)
keyT = [k for k, h_ in zip(keyT, has) if h_]
KS = np.array([kstar[k] for k in keyT])
ZR = np.array([zr[k] for k in keyT])
nn = cnt["n"].to_numpy(dtype=float)
parts = []
for hi, h in enumerate(H):
    Mh = cnt[cols[hi]].to_numpy(dtype=float)
    ls = np.log((Mh[np.arange(len(Mh)), KS[:, hi]] + 0.5) / (nn + 16.0))
    pr = Mh / Mh.sum(1, keepdims=True)
    mu = pr @ CEN
    sd = np.sqrt(np.maximum(pr @ CEN ** 2 - mu ** 2, 1e-9))
    parts.append(pd.DataFrame({"uid": cnt["uid"].to_numpy(), "asset": cnt["asset"].to_numpy(), "T": cnt["T"].to_numpy(),
                               "h": h, "ls": ls, "mu": mu, "sd": sd, "z": ZR[:, hi]}))
F = pd.concat(parts, ignore_index=True)
F["med"] = F.groupby(["asset", "T", "h"])["ls"].transform("median")
F["ex"] = F["ls"] - F["med"]
med_row = F.groupby(["asset", "T", "h"])["med"].first()
print("realised z RMS by h:", F.drop_duplicates(["asset", "T", "h"]).groupby("h")["z"].apply(lambda x: float(np.sqrt((x.clip(-6.2, 6.2) ** 2).mean()))).round(3).to_dict())

# top earners now (pot 1h weight) for reference
try:
    cur = rpq("bx_pot_credit/current.parquet")
    w1h = cur[cur["pot"] == "1h"].set_index("uid")["final_weight"].sort_values(ascending=False)
    topw = [int(u) for u in w1h.head(10).index]
except Exception as e:
    print("current.parquet", repr(e)[:100])
    topw = []
per = F.groupby("uid").agg(n=("ls", "size"), ex=("ex", "mean")).query("n >= 400").sort_values("ex", ascending=False)
print("\n=== field: mean excess log score per key (nats/row-horizon), keys with >=400 rows:", len(per))
print("quantiles", per["ex"].quantile([0.1, 0.25, 0.5, 0.75, 0.9, 0.95]).round(4).to_dict())
print("top 12:", [(int(u), round(x, 4)) for u, x in per["ex"].head(12).items()])
print("top-weight keys (1h pot):", [(u, round(float(per["ex"].get(u, np.nan)), 4)) for u in topw])
for grp in ("h", "asset"):
    t = F[F["uid"].isin(per.head(10).index)].groupby(grp)["ex"].mean().round(4).to_dict()
    print(f"top-10 keys excess by {grp}:", t)

T10 = F[F["uid"].isin(per.head(10).index)]
ALL = F[F["uid"].isin(per.index)]
for nm, G in (("top10", T10), ("all", ALL)):
    cc = G.groupby("h").apply(lambda g: float(np.corrcoef(g["mu"], g["z"])[0, 1])).round(3).to_dict()
    print(f"{nm}: corr(forecast centre, realised z) by h {cc}; mean forecast sd by h {G.groupby('h')['sd'].mean().round(3).to_dict()}")

# ---------- our model on the same rounds ----------
SYM = {"BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT", "XRP": "XRPUSDT"}
t_end = max(T for _, T in zr) + 120
t_beg = min(T for _, T in zr) - 31 * 86400


def binance(sym):
    out, s = [], t_beg * 1000
    while s < t_end * 1000:
        u = f"{BIN}/api/v3/klines?symbol={sym}&interval=1m&startTime={s}&endTime={t_end * 1000}&limit=1000"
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
    return pd.Series({t: c for t, c in out}).sort_index()


closes = {a: binance(s) for a, s in SYM.items()}
try:
    hl = rpq("bx_pot_credit/px1m.parquet")
    h1 = hl[hl["asset"] == "HYPE"]
    closes["HYPE"] = pd.Series(h1["close"].astype(float).to_numpy(), index=unix(h1["minute_ts"]).to_numpy()).sort_index()
except Exception as e:
    print("px1m", repr(e)[:100])
for a, s in closes.items():
    print("closes", a, len(s), datetime.fromtimestamp(int(s.index[0]), timezone.utc), datetime.fromtimestamp(int(s.index[-1]), timezone.utc))

ours = []  # (variant, asset, T, h, ls)
VOLS = {"hl90": None, "ts15-30-180": (15.0, 30.0, 180.0), "ts10-20-240": (10.0, 20.0, 240.0)}
PARAMS = [(ms, vn, pv) for ms in (False, True) for vn in VOLS for pv in (0.0, 0.2)]
modeling.HALFLIFE_MIN[3600] = 90.0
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
    for ms, vn, pv in PARAMS:
        modeling.MINUTE_SEASON = ms
        modeling.TWO_SPEED = {3600: VOLS[vn]} if VOLS[vn] else {}
        modeling.PATH_VOL_SD[3600] = pv
        out = modeling.simulate(a, datetime.fromtimestamp(T, timezone.utc).isoformat(), 60, 3600, 1000, ctx,
                                extra_steps=5, seed=T % (2**31))
        lp = np.log(np.array(out[2:]))
        for hi, h in enumerate(H):
            sd = sgm * np.sqrt(h / 60)
            r_base = lp[:, h] - lp[:, 0]  # paths start at P(T); step j = candle T+j
            for sc in SCALES:
                c = np.bincount(kbin(r_base * sc / sd), minlength=32)
                ours.append((f"{'ms' if ms else 'hs'}_{vn}_pv{pv}|{sc}", a, T, h, float(np.log((c[ks[hi]] + 0.5) / 1016.0))))
O = pd.DataFrame(ours, columns=["var", "asset", "T", "h", "ls"])
O = O.join(med_row, on=["asset", "T", "h"])
O["ex"] = O["ls"] - O["med"]
print("\n=== our model: mean excess vs field median (nats/row-horizon)")
O["model"] = O["var"].str.split("|").str[0]
O["sc"] = O["var"].str.split("|").str[1].astype(float)
g = O.groupby(["model", "h", "sc"])["ex"].mean().reset_index()
rows = []
for mdl, gm in g.groupby("model"):
    s1 = gm[gm["sc"] == 1.0].set_index("h")["ex"]
    bh = gm.loc[gm.groupby("h")["ex"].idxmax()].set_index("h")
    rows.append((mdl, float(s1.mean()), float(bh["ex"].mean()), {int(h): float(x) for h, x in bh["sc"].items()},
                 {int(h): round(float(x), 4) for h, x in bh["ex"].items()}))
rows.sort(key=lambda r: -r[2])
print("model | excess at scale 1 | excess with best scale per horizon | best scales | by h")
for r in rows:
    print(f"  {r[0]:24s} {r[1]:+.4f}  {r[2]:+.4f}  {r[3]}  {r[4]}")
best_model = rows[0][0]
bsc = rows[0][3]
OB = O[(O["model"] == best_model) & (O.apply(lambda x: x["sc"] == bsc[int(x["h"])], axis=1))]
print("best by asset:", OB.groupby("asset")["ex"].mean().round(4).to_dict())
tab = pd.Series({rows[0][0]: rows[0][2]})
rank_base = (per["ex"] > float(tab.iloc[0])).sum()
print(f"our best variant would rank about {rank_base + 1} of {len(per)} keys by mean excess")
live = F[F["uid"] == OUR_UID]
print("our live rows in these days:", len(live))
