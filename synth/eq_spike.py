"""24h_eq spike blocks: where does the block winner's big credit come from, and could it have been foreseen?
Public data only. Part 1: every FINAL 24h_eq block since START: max credit, winner, p90, ours, and how rough the block
was (share of (round, horizon) cells with realised |z| >= 2 / >= 3 against the published sigma).
Part 2: for blocks with max >= SPIKE: the winner's gain proxy (log-score gain from mixing 10% of the key into the field
mixture) by asset x horizon and by round start hour (UTC), the top cells with realised z, and the tail mass
(|z| >= 2.4 bins) of the winner, the field and us at those cells. Env: START, SPIKE, MAXBLK."""
import io, os, time, urllib.request
from datetime import datetime, timezone
import numpy as np, pandas as pd, pyarrow.parquet as pq

B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"
START = os.environ.get("START", "2026-12-01")
SPIKE = float(os.environ.get("SPIKE", "5"))
MAXBLK = int(os.environ.get("MAXBLK", "16"))
OURS = 18
H = [5, 30, 180, 1440]
EDGES = np.arange(-6.0, 6.0001, 0.4)
CEN = np.concatenate([[-6.2], (EDGES[:-1] + EDGES[1:]) / 2, [6.2]])
CRYPTO = {"BTC", "ETH", "SOL", "XRP", "HYPE"}
pd.set_option("display.width", 260); pd.set_option("display.max_columns", 40); pd.set_option("display.max_rows", 300)


def rpq(rel):
    for i in range(3):
        try:
            return pq.read_table(io.BytesIO(urllib.request.urlopen(B + rel, timeout=300).read())).to_pandas()
        except Exception as e:
            err = e; time.sleep(3)
    raise err


def unix(col):
    if np.issubdtype(col.dtype, np.number):
        v = col.astype("int64"); return v // 1000 if v.median() > 1e11 else v
    return (pd.to_datetime(col, utc=True).astype("int64") // 10**9).astype("int64")


# ---------------- Part 1: blocks ----------------
bl, meta = rpq("bx_pot_credit/blocks.parquet"), rpq("bx_pot_credit/blocks_meta.parquet")
final = meta[meta["status"].astype(str).str.upper().str.startswith("FINAL")][["pot", "block_start"]]
bl = bl.merge(final, on=["pot", "block_start"])
bl = bl[bl["pot"].astype(str) == "24h_eq"].copy()
bl["B"] = unix(bl["block_start"])
t_start = int(pd.Timestamp(START + "T00:00:00Z").timestamp())
bl = bl[bl["B"] >= t_start]
rows = []
for b, g in bl.groupby("B"):
    g = g.sort_values("credit", ascending=False)
    c = g["credit"].to_numpy(float)
    o = g.loc[g["uid"] == OURS, "credit"]
    rows.append(dict(B=b, block=datetime.fromtimestamp(b, timezone.utc).strftime("%m-%d %a %HZ"), players=len(g),
                     max=c[0], win=int(g["uid"].iloc[0]), second=c[1] if len(c) > 1 else np.nan,
                     uid2=int(g["uid"].iloc[1]) if len(c) > 1 else -1, p90=np.quantile(c, 0.9),
                     ours=float(o.iloc[0]) if len(o) else np.nan))
BT = pd.DataFrame(rows).set_index("B")

# per date: counts (equity-type assets only) + prices, roughness for every block, detail for spike blocks
PXC = {}


def prices_for(hrs):
    out = []
    for h in hrs:
        if h not in PXC:
            t = datetime.fromtimestamp(h, timezone.utc)
            try:
                p = rpq(f"prices/date={t:%Y-%m-%d}/hour={t:%H}/prices.parquet")
                p = p[(p["competition"].astype(str) == "24h") & ~p["asset"].isin(CRYPTO)][["asset", "start_time", "grid_ts", "price"]]
                p = p.assign(T=unix(p["start_time"]), G=unix(p["grid_ts"]))[["asset", "T", "G", "price"]]
                PXC[h] = p[(p["G"] - p["T"]).isin([0] + [x * 60 for x in H])]
            except Exception:
                PXC[h] = None
        if PXC[h] is not None:
            out.append(PXC[h])
    return pd.concat(out, ignore_index=True)


spike_set = set(BT[BT["max"] >= SPIKE].sort_values("max", ascending=False).head(MAXBLK).index)
detail = {}
for d in sorted({datetime.fromtimestamp(b, timezone.utc).strftime("%Y-%m-%d") for b in BT.index}):
    blocks_d = [b for b in BT.index if datetime.fromtimestamp(b, timezone.utc).strftime("%Y-%m-%d") == d]
    try:
        cnt = rpq(f"bx_pot_credit/binned/competition=24h/date={d}/counts.parquet")
    except Exception as e:
        print("no counts", d, repr(e)[:120]); continue
    cnt = cnt[~cnt["asset"].isin(CRYPTO)].reset_index(drop=True); cnt["T"] = unix(cnt["start_time"])
    b0 = min(blocks_d)
    px = prices_for(range(b0, b0 + 3600 * (24 + 27), 3600))
    P = px.drop_duplicates(["asset", "T", "G"]).set_index(["asset", "T", "G"])["price"].astype(float)
    sig = cnt.groupby(["asset", "T"])["sigma"].first()
    zr = {}
    for (a, T), s in sig.items():
        try:
            p0 = P[(a, T, T)]
            zr[(a, T)] = np.array([np.log(P[(a, T, T + h * 60)] / p0) / (s * np.sqrt(h / 60)) for h in H])
        except KeyError:
            pass
    cnt = cnt[[k in zr for k in zip(cnt["asset"], cnt["T"])]].reset_index(drop=True)
    if len(cnt) == 0:
        print("no scorable rounds", d); continue
    ZR = np.array([zr[k] for k in zip(cnt["asset"], cnt["T"])])
    KS = np.searchsorted(EDGES, ZR, side="right")
    cols = [[f"h{h}_b{b:02d}" for b in range(32)] for h in H]
    PR = np.stack([(cnt[c].to_numpy(np.float32) + 0.5) / (cnt["n"].to_numpy(np.float32)[:, None] + 16.0) for c in cols], axis=1)
    RID = cnt.groupby(["asset", "T"]).ngroup().to_numpy()
    MIX = np.zeros((RID.max() + 1, len(H), 32)); np.add.at(MIX, RID, PR); MIX /= np.bincount(RID)[:, None, None]
    n = len(cnt); hix = np.arange(len(H))[None, :]
    p_at = PR[np.arange(n)[:, None], hix, KS]; m_at = MIX[RID][np.arange(n)[:, None], hix, KS]
    GAIN = np.log(0.9 * m_at + 0.1 * p_at) - np.log(m_at)
    TAIL = PR[:, :, :9].sum(2) + PR[:, :, 23:].sum(2)          # mass at |z| >= 2.4
    MTAIL = MIX[:, :, :9].sum(2) + MIX[:, :, 23:].sum(2)
    mu = PR @ CEN; sd = np.sqrt(np.maximum(PR @ CEN ** 2 - mu ** 2, 1e-9))
    rmu = MIX @ CEN; rsd = np.sqrt(np.maximum(MIX @ CEN ** 2 - rmu ** 2, 1e-9))
    first = pd.DataFrame({"rid": RID, "T": cnt["T"].to_numpy()}).drop_duplicates("rid").sort_values("rid")
    rT = first["T"].to_numpy(); rz = np.abs(np.array([ZR[np.argmax(RID == r)] for r in first["rid"]]))
    for b in blocks_d:
        m = (rT >= b) & (rT < b + 43200)
        if not m.any():
            continue
        z = rz[m]
        BT.loc[b, "rounds"] = int(m.sum()); BT.loc[b, "z2_share"] = (z >= 2).mean(); BT.loc[b, "z3_share"] = (z >= 3).mean()
        BT.loc[b, "absz1440"] = z[:, 3].mean(); BT.loc[b, "absz5"] = z[:, 0].mean()
        BT.loc[b, "fieldsd1440"] = rsd[first["rid"].to_numpy()[m], 3].mean()
        BT.loc[b, "fieldtail1440"] = MTAIL[first["rid"].to_numpy()[m], 3].mean()
        o = (cnt["uid"].to_numpy() == OURS) & (cnt["T"].to_numpy() >= b) & (cnt["T"].to_numpy() < b + 43200)
        if o.any():
            BT.loc[b, "our_sdr1440"] = (sd[o, 3] / rsd[RID[o], 3]).mean()
        if b not in spike_set:
            continue
        r = BT.loc[b]
        L = [f"\n######## block {r['block']}  max {r['max']:+.2f} uid {r['win']} | 2nd {r['second']:+.2f} uid {r['uid2']} | ours {r['ours']:+.3f}"]
        sel = (cnt["T"].to_numpy() >= b) & (cnt["T"].to_numpy() < b + 43200)
        for u, tag in ((int(r["win"]), "WIN"), (int(r["uid2"]), "2ND"), (OURS, "OURS")):
            su = sel & (cnt["uid"].to_numpy() == u)
            if su.sum() == 0:
                L.append(f"  {tag} uid {u}: absent"); continue
            i = np.where(su)[0]
            g = pd.DataFrame({"asset": cnt["asset"].to_numpy()[i], "hr": (cnt["T"].to_numpy()[i] // 3600) % 24})
            for hi, h in enumerate(H):
                g[f"g{h}"] = GAIN[i, hi]
            g["gsum"] = g[[f"g{h}" for h in H]].sum(1)
            L.append(f"  {tag} uid {u}: rows {len(i)}  gain sum {g['gsum'].sum():+.3f}  by horizon " +
                     " ".join(f"h{h} {g[f'g{h}'].sum():+.3f}" for h in H))
            L.append("    by asset: " + str(g.groupby("asset")["gsum"].sum().round(3).sort_values(ascending=False).to_dict()))
            L.append("    by start hour UTC: " + str(g.groupby("hr")["gsum"].sum().round(3).sort_values(ascending=False).head(6).to_dict()))
            L.append("    width vs field h1440 by asset: " + str(pd.Series(sd[i, 3] / rsd[RID[i], 3]).groupby(g["asset"].to_numpy()).mean().round(2).to_dict()))
            L.append("    width vs field h5 by asset: " + str(pd.Series(sd[i, 0] / rsd[RID[i], 0]).groupby(g["asset"].to_numpy()).mean().round(2).to_dict()))
            L.append("    centre shift vs field (z) h1440 by asset: " + str(pd.Series(mu[i, 3] - rmu[RID[i], 3]).groupby(g["asset"].to_numpy()).mean().round(2).to_dict()))
            if tag == "WIN":
                flat = sorted(((GAIN[k, hi], k, hi) for k in i for hi in range(len(H))), reverse=True)
                L.append("    top cells: asset start(UTC) h | realised z | gain | tail mass winner / field / ours")
                for gv, k, hi in flat[:10]:
                    ro = np.where((RID == RID[k]) & (cnt["uid"].to_numpy() == OURS))[0]
                    ot = TAIL[ro[0], hi] if len(ro) else np.nan
                    L.append(f"      {cnt['asset'].iat[k]:7s} {datetime.fromtimestamp(int(cnt['T'].iat[k]), timezone.utc):%m-%d %a %H:%M} "
                             f"h{H[hi]:<5d} z {ZR[k, hi]:+6.2f}  gain {gv:+.3f}  tail {TAIL[k, hi]:.3f} / {MTAIL[RID[k], hi]:.3f} / {ot:.3f}")
        detail[b] = "\n".join(L)
    del cnt, PR, GAIN
    print("date", d, "done", flush=True)

print("\n=== 24h_eq FINAL blocks: winner credit vs roughness (realised |z| vs published sigma; fieldsd/fieldtail = field mixture)")
print(BT.round(3).to_string())
ok = BT.dropna(subset=["z3_share"])
for c in ("z3_share", "z2_share", "absz1440", "absz5"):
    print(f"corr(max, {c}) {np.corrcoef(ok['max'], ok[c])[0, 1]:+.2f}", end="  ")
print(f"corr(max, absz1440/fieldsd) {np.corrcoef(ok['max'], ok['absz1440'] / ok['fieldsd1440'])[0, 1]:+.2f}")
print("block wins by uid (top 10):", BT["win"].value_counts().head(10).to_dict())
for b in sorted(detail, key=lambda x: -BT.loc[x, "max"]):
    print(detail[b])
print("done")
