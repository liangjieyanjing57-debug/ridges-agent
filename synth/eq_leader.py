"""24h_eq: where did the pot leader's big credit come from? Per block (rounds starting in [b, b+12h)), per asset and horizon:
realised z, leader's probability at the realised bin vs the field mixture, the leader's width/centre vs the field."""
import io, time, urllib.request
from datetime import datetime, timezone
import numpy as np, pandas as pd, pyarrow.parquet as pq
B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"
H = [5, 30, 180, 1440]
EDGES = np.arange(-6.0, 6.0001, 0.4)
CEN = np.concatenate([[-6.2], (EDGES[:-1] + EDGES[1:]) / 2, [6.2]])
CRYPTO = {"BTC", "ETH", "SOL", "XRP", "HYPE"}
LEAD = [118, 240, 165]
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 40)
def rpq(rel):
    for i in range(3):
        try: return pq.read_table(io.BytesIO(urllib.request.urlopen(B + rel, timeout=300).read())).to_pandas()
        except Exception as e: err = e; time.sleep(3)
    raise err
def unix(col):
    if np.issubdtype(col.dtype, np.number):
        v = col.astype("int64"); return v // 1000 if v.median() > 1e11 else v
    return (pd.to_datetime(col, utc=True).astype("int64") // 10**9).astype("int64")
DAYS = ["2026-12-16", "2026-12-17", "2026-12-18", "2026-12-19"]
cnt = []
for d in DAYS:
    try: cnt.append(rpq(f"bx_pot_credit/binned/competition=24h/date={d}/counts.parquet"))
    except Exception as e: print("no counts", d, e)
cnt = pd.concat(cnt, ignore_index=True); cnt["T"] = unix(cnt["start_time"])
cnt = cnt[~cnt["asset"].isin(CRYPTO)].reset_index(drop=True)
print("counts cols", [c for c in cnt.columns if not c.startswith("h")][:20], "rows", len(cnt))
px = []
d0 = datetime(2026, 12, 16, tzinfo=timezone.utc)
for k in range(24 * 5):
    t = datetime.fromtimestamp(d0.timestamp() + 3600 * k, timezone.utc)
    try:
        p = rpq(f"prices/date={t:%Y-%m-%d}/hour={t:%H}/prices.parquet")
        px.append(p[p["competition"].astype(str) == "24h"][["asset", "start_time", "grid_ts", "price"]])
    except Exception: pass
px = pd.concat(px, ignore_index=True); px["T"], px["G"] = unix(px["start_time"]), unix(px["grid_ts"])
P = px.drop_duplicates(["asset", "T", "G"]).set_index(["asset", "T", "G"])["price"].astype(float)
sig = cnt.groupby(["asset", "T"])["sigma"].first()
zr = {}
for (a, T), s in sig.items():
    try:
        p0 = P[(a, T, T)]; zr[(a, T)] = np.array([np.log(P[(a, T, T + h * 60)] / p0) / (s * np.sqrt(h / 60)) for h in H])
    except KeyError: pass
cnt = cnt[[k in zr for k in zip(cnt["asset"], cnt["T"])]].reset_index(drop=True)
KS = np.array([np.searchsorted(EDGES, zr[k], side="right") for k in zip(cnt["asset"], cnt["T"])])
cols = [[f"h{h}_b{b:02d}" for b in range(32)] for h in H]
PR = np.stack([(cnt[c].to_numpy(float) + 0.5) / (cnt["n"].to_numpy(float)[:, None] + 16.0) for c in cols], axis=1)
cnt["rid"] = cnt.groupby(["asset", "T"]).ngroup()
MIX = np.zeros((cnt["rid"].max() + 1, len(H), 32)); np.add.at(MIX, cnt["rid"].to_numpy(), PR)
MIX /= np.bincount(cnt["rid"].to_numpy())[:, None, None]
n = len(cnt); hix = np.arange(len(H))[None, :]
p_at = PR[np.arange(n)[:, None], hix, KS]; m_at = MIX[cnt["rid"].to_numpy()][np.arange(n)[:, None], hix, KS]
mu = PR @ CEN; sd = np.sqrt(np.maximum(PR @ CEN ** 2 - mu ** 2, 1e-9))
mmu = MIX[cnt["rid"].to_numpy()] @ CEN; msd = np.sqrt(np.maximum(MIX[cnt["rid"].to_numpy()] @ CEN ** 2 - mmu ** 2, 1e-9))
gain = np.log(0.9 * m_at + 0.1 * p_at) - np.log(m_at)
for b0 in ("2026-12-17T00", "2026-12-17T12", "2026-12-18T00", "2026-12-18T12", "2026-12-19T00"):
    t0 = int(pd.Timestamp(b0 + ":00:00Z").timestamp()); t1 = t0 + 43200
    sel = (cnt["T"] >= t0) & (cnt["T"] < t1)
    print(f"\n######## block {b0}Z: rounds {sel.sum()} rows, players/round ~{cnt[sel].groupby('rid').size().median()}")
    z = pd.DataFrame([zr[(a, T)] for a, T in zip(cnt.loc[sel, 'asset'], cnt.loc[sel, 'T'])], columns=[f"z{h}" for h in H])
    z["asset"] = cnt.loc[sel, "asset"].to_numpy()
    print("realised z (mean |z| by asset):"); print(z.groupby("asset")[[f"z{h}" for h in H]].agg(lambda v: np.abs(v).mean()).round(2).to_string())
    print("realised z (mean, signed):"); print(z.groupby("asset")[[f"z{h}" for h in H]].mean().round(2).to_string())
    for u in LEAD:
        su = sel & (cnt["uid"] == u)
        if su.sum() == 0: print("uid", u, "absent"); continue
        i = np.where(su)[0]
        g = pd.DataFrame({"asset": cnt.loc[su, "asset"].to_numpy()})
        for hi, h in enumerate(H):
            g[f"gain{h}"] = gain[i, hi]; g[f"sdr{h}"] = sd[i, hi] / msd[i, hi]; g[f"mu{h}"] = mu[i, hi] - mmu[i, hi]
        print(f"-- uid {u}: {len(i)} rows; gain (log, x0.1 mixture) sum by asset and horizon")
        print(g.groupby("asset")[[f"gain{h}" for h in H]].sum().round(3).to_string())
        print("   width vs field (sd ratio) / centre shift vs field (z units), mean by asset:")
        print(pd.concat([g.groupby("asset")[[f"sdr{h}" for h in H]].mean().round(2), g.groupby("asset")[[f"mu{h}" for h in H]].mean().round(2)], axis=1).to_string())
