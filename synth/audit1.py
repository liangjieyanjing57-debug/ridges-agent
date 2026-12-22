"""Audit from first principles (diagnosis only, nothing is tuned here). Args: vendor, data, model dir. Env POT, STEP.
A coverage of uid 18; B every key's mean log score vs the equal-weight mixture (are individuals below it by nature?
where are we, where are the leaders) and its marginal value (gain from 5% weight in the mixture);
C cost of using 1000 random paths (vs the same model without sampling noise); D value of fresher context."""
import glob, os, sys, time
from datetime import datetime, timezone
import numpy as np, pandas as pd, pyarrow.parquet as pq
V, DATA, MODEL = sys.argv[1:4]
sys.path[:0] = [MODEL, os.path.join(V, "tools"), V]
from sn50 import bx_density as D, bx_data
import modeling as M
POT = os.environ["POT"]; STEP = int(os.environ.get("STEP", "3")); COMP = "1h" if POT == "1h" else "24h"
CR = ["BTC", "ETH", "SOL", "XRP", "HYPE"]; EQ = ["XAU", "SP500", "NVDAX", "GOOGLX", "TSLAX", "AAPLX", "WTIOIL", "SPCX"]
ASSETS = EQ if POT == "24h_eq" else CR
tl, ti = (3600, 60) if COMP == "1h" else (86400, 300)
UNIT = 900 if COMP == "1h" else 3600
NBIG = 20000 if COMP == "1h" else 8000
if getattr(M, "IV_GAP", None) is None and (M.IV_ADJ_24H or getattr(M, "IV_ADJ_1H", None)):
    import ivsig; M.IV_GAP = ivsig.TableGap(os.path.join(MODEL, "data", "iv_sig.parquet"))
sec = lambda x: np.where(x.astype("int64") > 1e11, x.astype("int64") // 1000, x.astype("int64"))
T0 = int(pd.Timestamp("2026-12-01", tz="UTC").timestamp())
parts, cov = [], []
for f in sorted(glob.glob(f"{DATA}/counts/*.parquet")):
    t = pq.read_table(f).to_pandas(); t = t[t["asset"].isin(ASSETS)].copy(); t["T"] = sec(t["start_time"])
    t = t[t["T"] >= T0]
    if len(t) == 0: continue
    st = t[[bx_data.on_stride(COMP, int(x)) for x in t["T"]]]
    tot = st.drop_duplicates(["asset", "T"]).groupby("asset").size(); us = st[st["uid"] == 18].groupby("asset").size()
    cov.append((os.path.basename(f)[:10], {a: f"{int(us.get(a, 0))}/{int(tot.get(a, 0))}" for a in ASSETS}))
    parts.append(st[(st["T"] // UNIT) % STEP == 0])
print("A. on-stride rounds uid 18 / all published, by day")
for c in cov[-5:]: print("  ", c)
cnt = pd.concat(parts, ignore_index=True); del parts
H = sorted({int(c.split("_")[0][1:]) for c in cnt.columns if c.startswith("h") and "_b" in c}); NB = 32
cols = [[f"h{h}_b{b:02d}" for b in range(NB)] for h in H]
P = pd.read_parquet(f"{DATA}/prices_all.parquet"); P["G"] = sec(P["grid_ts"])
PX = {a: g.drop_duplicates("G").set_index("G")["price"].astype(float).sort_index() for a, g in P.groupby("asset")}
closes = {}
for f in glob.glob(f"{DATA}/binance/*.parquet"):
    d = pd.read_parquet(f); closes[os.path.basename(f)[:-8]] = d.set_index("ts")[["high", "low", "close", "volume", "trades"]].astype(float).sort_index()
hl = pd.read_parquet(f"{DATA}/bx_pot_credit/px1m.parquet"); hl["t"] = sec(hl["minute_ts"])
for a, g in hl.groupby("asset"):
    if a not in closes: closes[a] = pd.Series(g["close"].astype(float).to_numpy(), index=g["t"].to_numpy()).sort_index()
kt = lambda c: (c + 0.5) / (c.sum(-1, keepdims=True) + NB / 2)
keyrows, dep, t0 = [], [], time.time()
for (T, a), g in cnt.groupby(["T", "asset"]):
    grid = T + ti * np.arange(tl // ti + 1); real = PX[a].reindex(grid) if a in PX else None
    if real is None or real.iloc[[0] + [h * 60 // ti for h in H]].isna().any(): continue
    s = float(g["sigma"].iloc[0]); rk = D.counts_from_paths(real.ffill().to_numpy()[None], s, COMP).argmax(1)
    C = np.stack([g[c].to_numpy(float) for c in cols], 1); p = kt(C); mix = p.mean(0); hi = np.arange(len(H))
    pk = p[:, hi, rk]; mk = mix[hi, rk]
    keyrows.append(pd.DataFrame({"uid": np.repeat(g["uid"].to_numpy(), len(H)), "T": T, "h": np.tile(H, len(g)),
        "rel": (np.log(pk) - np.log(mk)).ravel(), "val": (np.log(.95 * mk + .05 * pk) - np.log(mk)).ravel()}))
    c = closes[a]
    def sim(n, lag, seed):
        x = c[(c.index > T - 30 * 86400) & (c.index <= T - lag)].copy(); x.index = pd.to_datetime(x.index, unit="s", utc=True)
        x = x.to_frame("close") if isinstance(x, pd.Series) else x
        return D.counts_from_paths(np.array(M.simulate(a, datetime.fromtimestamp(T, timezone.utc).isoformat(), ti, tl, n, x, seed=seed)[2:]), s, COMP).astype(float)
    if ((c.index > T - 30 * 86400) & (c.index <= T - 180)).sum() < 1000: continue
    sd = T % (2**31)
    r = dict(asset=a, T=T); small = kt(sim(1000, 180, sd)); big = sim(NBIG, 180, sd + 1); f1 = sim(NBIG, 120, sd + 1); f0 = sim(NBIG, 60, sd + 1)
    q = lambda b: kt(b / b.sum(-1, keepdims=True) * 1000)
    for nme, pp in (("n1000", small), ("exact", q(big)), ("fresh60s", q(f1)), ("fresh120s", q(f0))):
        for j, h in enumerate(H):
            dep.append(dict(**r, h=h, v=nme, rel=np.log(pp[j, rk[j]]) - np.log(mk[j]), val=np.log(.95 * mk[j] + .05 * pp[j, rk[j]]) - np.log(mk[j])))
print(f"rounds {len(keyrows)} in {time.time()-t0:.0f}s")
K = pd.concat(keyrows); DP = pd.DataFrame(dep); nr = K.groupby(["T"]).ngroups
n = K.groupby("uid").size(); full = n[n >= .6 * n.max()].index
A = K[K.uid.isin(full)].groupby("uid")[["rel", "val"]].mean()
print(f"B. keys with >=60% of rounds: {len(A)}; mean log score minus mixture: best {A.rel.max():+.4f}  p90 {A.rel.quantile(.9):+.4f}  median {A.rel.median():+.4f}; share above the mixture {(A.rel>0).mean():.3f}")
print("   top 12 by score:", {int(u): round(v, 4) for u, v in A.rel.nlargest(12).items()})
print("   top 12 by marginal value x1000:", {int(u): round(v * 1000, 3) for u, v in A.val.nlargest(12).items()})
AH = K[K.uid.isin(full)].groupby(["uid", "h"])["rel"].mean().unstack()
print("   by horizon best/median:", {h: (round(AH[h].max(), 3), round(AH[h].median(), 3)) for h in H})
L = K.groupby("uid")[["rel", "val"]].mean()
for u in (18, 23, 113, 165, 114, 211, 66, 118): 
    if u in L.index: print(f"   uid {u}: rel {L.rel[u]:+.4f} val x1000 {1000*L.val[u]:+.3f} rows {n[u]}")
hv = K.assign(half=np.where(K["T"] < K["T"].median(), 0, 1)); X = hv[hv.uid.isin(full)].groupby(["uid", "half"])[["rel", "val"]].mean().unstack().dropna()
print("   is it skill? rank corr first half vs second half: score %.2f, value %.2f" % (X["rel"].corr(method="spearman").iloc[0, 1], X["val"].corr(method="spearman").iloc[0, 1]))
print("C/D. our model:")
print(DP.groupby("v")[["rel", "val"]].mean().assign(val=lambda x: x.val * 1000).round(4).to_string())
print(DP.pivot_table(index="h", columns="v", values="rel").round(4).to_string())
for v in ("n1000", "exact", "fresh60s", "fresh120s"):
    m = DP[DP.v == v]; print(f"   {v}: would rank {(A.rel > m.rel.mean()).sum()+1} of {len(A)+1} by score, {(A.val > m.val.mean()).sum()+1} by marginal value")
W = DP.pivot_table(index=["asset", "T", "h"], columns="v", values="rel")
for v in ("exact", "fresh60s", "fresh120s"):
    base = "n1000" if v == "exact" else "exact"; dd = (W[v] - W[base]).groupby(level="T").mean(); day = dd.groupby(dd.index // 86400).mean()
    print(f"   {v} minus {base}: {dd.mean():+.4f}/row, days better {(day>0).sum()} of {len(day)}")
print("done")
