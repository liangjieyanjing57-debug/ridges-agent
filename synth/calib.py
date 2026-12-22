"""Where are the field and our deployed model (dep) miscalibrated? One row per (round, horizon).

For rounds of POT starting 2026-12-01 .. 2026-12-21 (every STEP-th round on the scorer's stride): the realised bin, the
field's equal-weight mixture (KT-smoothed counts of every published key), and dep's forecast rebuilt like the replay
(same context, same seed, binned by the scoring code's counts_from_paths) at width multipliers S on the log-returns.
Writes calib_design.parquet (rounds starting before 2026-12-15) and calib_holdout.parquet (2026-12-15 onwards) so the
hold-out rows can be kept unread until the variant is fixed.
Args: vendor dir, data dir (replay_data), model dir (synth). Env: POT, STEP.
"""
import glob, os, sys, time
from datetime import datetime, timezone
import numpy as np, pandas as pd, pyarrow.parquet as pq

V, DATA, MODEL = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, V); sys.path.insert(0, os.path.join(V, "tools")); sys.path.insert(0, MODEL)
from sn50 import bx_density as D, bx_data
import modeling as M

POT = os.environ.get("POT", "24h_eq")
STEP = int(os.environ.get("STEP", "2"))
COMP = "1h" if POT == "1h" else "24h"
CRYPTO = ["BTC", "ETH", "SOL", "XRP", "HYPE"]
EQ = ["XAU", "SP500", "NVDAX", "GOOGLX", "TSLAX", "AAPLX", "WTIOIL", "SPCX"]
ASSETS = EQ if POT == "24h_eq" else CRYPTO
T0 = int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp())
T1 = int(datetime(2026, 12, 22, tzinfo=timezone.utc).timestamp())
TSPLIT = int(datetime(2026, 12, 15, tzinfo=timezone.utc).timestamp())
S = [0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.15, 1.3, 1.5, 1.75, 2.0]
tl, ti = (3600, 60) if COMP == "1h" else (86400, 300)

if (getattr(M, "IV_ADJ_24H", None) or getattr(M, "IV_ADJ_1H", None)) and getattr(M, "IV_GAP", None) is None:
    import ivsig
    M.IV_GAP = ivsig.TableGap(os.path.join(MODEL, "data", "iv_sig.parquet"))

# counts (the scorer's ens rows) for the pot
UNIT = 900 if COMP == "1h" else 3600            # sample every STEP-th round time (15 min / 1 h grid)
parts = []
for f in sorted(glob.glob(f"{DATA}/counts/*.parquet")):
    t = pq.read_table(f).to_pandas()
    t = t[t["asset"].isin(ASSETS)].copy()
    t["T"] = t["start_time"].astype("int64")
    t["T"] = np.where(t["T"] > 1e11, t["T"] // 1000, t["T"])
    t = t[(t["T"] >= T0) & (t["T"] < T1) & ((t["T"] // UNIT) % STEP == 0)]
    parts.append(t)
cnt = pd.concat(parts, ignore_index=True)
H = sorted({int(c.split("_")[0][1:]) for c in cnt.columns if c.startswith("h") and "_b" in c})
NB = len([c for c in cnt.columns if c.startswith(f"h{H[0]}_b")])
cols = [[f"h{h}_b{b:02d}" for b in range(NB)] for h in H]
print("pot", POT, "horizons", H, "bins", NB, "count rows", len(cnt), flush=True)

# realised grid prices
P = pd.read_parquet(f"{DATA}/prices_all.parquet")
P["G"] = P["grid_ts"].astype("int64"); P["G"] = np.where(P["G"] > 1e11, P["G"] // 1000, P["G"])
PX = {a: g.set_index("G")["price"].astype(float).sort_index() for a, g in P.groupby("asset")}

# context closes exactly as the replay builds them
closes = {}
for f in glob.glob(f"{DATA}/binance/*.parquet"):
    d = pd.read_parquet(f)
    cc = [c for c in ("high", "low", "close", "volume", "trades") if c in d.columns]
    closes[os.path.basename(f)[:-8]] = d.set_index("ts")[cc].astype(float).sort_index()
hl = pd.read_parquet(f"{DATA}/bx_pot_credit/px1m.parquet")
mts = hl["minute_ts"].astype("int64"); hl["t"] = np.where(mts > 1e11, mts // 1000, mts)
for aa, g in hl.groupby("asset"):
    if aa not in closes:
        closes[aa] = pd.Series(g["close"].astype(float).to_numpy(), index=g["t"].to_numpy()).sort_index()


def kt(c, n):
    return (c + 0.5) / (n + NB / 2.0)


def pit(p, k):
    cdf = np.cumsum(p)
    return cdf[k] - 0.5 * p[k]


rounds = cnt.groupby(["asset", "T"])
keys = sorted((k for k in rounds.groups if bx_data.on_stride(COMP, k[1])), key=lambda x: (x[1], x[0]))
print("rounds to evaluate", len(keys), flush=True)
out, t0 = [], time.time()
for n_, (aa, T) in enumerate(keys):
    g = cnt.loc[rounds.groups[(aa, T)]]
    s = float(g["sigma"].iloc[0])
    px = PX.get(aa)
    if px is None:
        continue
    grid = T + ti * np.arange(tl // ti + 1)
    real = px.reindex(grid)
    if real.isna().iloc[[0] + [h * 60 // ti for h in H]].any():
        continue
    real = real.ffill().to_numpy()
    rk = D.counts_from_paths(real[None, :], s, COMP).argmax(axis=1)          # realised bin per horizon
    c = closes.get(aa)
    if c is None:
        continue
    ctx = c[(c.index > T - 30 * 86400) & (c.index <= T - 180)]
    if len(ctx) < 1000:
        continue
    ctx = ctx.copy(); ctx.index = pd.to_datetime(ctx.index, unit="s", utc=True)
    if isinstance(ctx, pd.Series):
        ctx = ctx.to_frame("close")
    sim = np.array(M.simulate(aa, datetime.fromtimestamp(T, timezone.utc).isoformat(), ti, tl, 1000, ctx, seed=T % (2**31))[2:])
    lr = np.log(sim / sim[:, [0]])
    dep_p = []
    for sc in S:
        cs = D.counts_from_paths(sim[:, [0]] * np.exp(sc * lr), s, COMP).astype(float)
        dep_p.append(kt(cs, cs.sum(axis=1, keepdims=True)))
    for hi, h in enumerate(H):
        k = int(rk[hi])
        C = g[cols[hi]].to_numpy(float)
        ns = g["n"].to_numpy(float)[:, None]
        mix = kt(C, ns).mean(axis=0)
        rec = dict(asset=aa, T=T, h=h, k=k, n_keys=len(g), field_lp=float(np.log(mix[k])), field_pit=float(pit(mix, k)))
        for j, sc in enumerate(S):
            rec[f"dep_lp_{sc}"] = float(np.log(dep_p[j][hi][k]))
        rec["dep_pit"] = float(pit(dep_p[S.index(1.0)][hi], k))
        out.append(rec)
    if n_ % 200 == 0:
        print(n_, "rounds", f"{time.time() - t0:.0f}s", flush=True)
O = pd.DataFrame(out)
O[O["T"] < TSPLIT].to_parquet("calib_design.parquet", index=False)
O[O["T"] >= TSPLIT].to_parquet("calib_holdout.parquet", index=False)
print("rows design", int((O["T"] < TSPLIT).sum()), "holdout", int((O["T"] >= TSPLIT).sum()), f"{time.time() - t0:.0f}s")
