"""Which rounds does a 24h BX block score? For FINAL 24h_eq blocks B, correlate each key's published block credit with
a log-score proxy (gain from mixing 10% of the key into the field mixture, summed over the key's rows) computed on
rounds starting in [B+s, B+s+12h) for shifts s = -36h, -24h, -12h, 0, +12h. The shift with the highest correlation
is the window the block scores. Also: does a key's credit track its proxy on the same window (sum of rows)?"""
import io, os, time, urllib.request
from datetime import datetime, timezone, timedelta
import numpy as np, pandas as pd, pyarrow.parquet as pq

B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"
POT = os.environ.get("POT", "24h_eq")
D0, D1 = os.environ.get("D0", "2026-12-08"), os.environ.get("D1", "2026-12-19")
H = [5, 30, 180, 1440]
EDGES = np.arange(-6.0, 6.0001, 0.4)
CRYPTO = {"BTC", "ETH", "SOL", "XRP", "HYPE"}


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


bl, meta = rpq("bx_pot_credit/blocks.parquet"), rpq("bx_pot_credit/blocks_meta.parquet")
final = meta[meta["status"].astype(str).str.upper().str.startswith("FINAL")][["pot", "block_start"]]
bl = bl.merge(final, on=["pot", "block_start"]); bl = bl[bl["pot"].astype(str) == POT].copy(); bl["B"] = unix(bl["block_start"])
t0 = int(pd.Timestamp(D0 + "T00:00:00Z").timestamp()); t1 = int(pd.Timestamp(D1 + "T12:00:00Z").timestamp())
bl = bl[(bl["B"] >= t0) & (bl["B"] <= t1)]
PXC = {}


def prices(h):
    if h not in PXC:
        t = datetime.fromtimestamp(h, timezone.utc)
        try:
            p = rpq(f"prices/date={t:%Y-%m-%d}/hour={t:%H}/prices.parquet")
            p = p[p["competition"].astype(str) == "24h"]
            p = p[~p["asset"].isin(CRYPTO)] if POT == "24h_eq" else p[p["asset"].isin(CRYPTO)]
            p = p.assign(T=unix(p["start_time"]), G=unix(p["grid_ts"]))
            PXC[h] = p[(p["G"] - p["T"]).isin([0] + [x * 60 for x in H])][["asset", "T", "G", "price"]]
        except Exception:
            PXC[h] = None
    return PXC[h]


rows = []
d = datetime.fromisoformat(D0) - timedelta(days=2)
while d <= datetime.fromisoformat(D1):
    ds = f"{d:%Y-%m-%d}"
    try:
        c = rpq(f"bx_pot_credit/binned/competition=24h/date={ds}/counts.parquet")
    except Exception as e:
        print("no counts", ds); d += timedelta(days=1); continue
    c = c[~c["asset"].isin(CRYPTO)] if POT == "24h_eq" else c[c["asset"].isin(CRYPTO)]
    c = c.reset_index(drop=True); c["T"] = unix(c["start_time"])
    h0 = int(pd.Timestamp(ds + "T00:00:00Z").timestamp())
    px = pd.concat([p for p in (prices(h0 + 3600 * k) for k in range(51)) if p is not None], ignore_index=True)
    P = px.drop_duplicates(["asset", "T", "G"]).set_index(["asset", "T", "G"])["price"].astype(float)
    sig = c.groupby(["asset", "T"])["sigma"].first(); zr = {}
    for (a, T), s in sig.items():
        try:
            p0 = P[(a, T, T)]; zr[(a, T)] = np.array([np.log(P[(a, T, T + h * 60)] / p0) / (s * np.sqrt(h / 60)) for h in H])
        except KeyError:
            pass
    c = c[[k in zr for k in zip(c["asset"], c["T"])]].reset_index(drop=True)
    if len(c):
        ZR = np.array([zr[k] for k in zip(c["asset"], c["T"])]); KS = np.searchsorted(EDGES, ZR, side="right")
        cols = [[f"h{h}_b{b:02d}" for b in range(32)] for h in H]
        PR = np.stack([(c[cc].to_numpy(np.float32) + 0.5) / (c["n"].to_numpy(np.float32)[:, None] + 16.0) for cc in cols], axis=1)
        RID = c.groupby(["asset", "T"]).ngroup().to_numpy()
        MIX = np.zeros((RID.max() + 1, len(H), 32)); np.add.at(MIX, RID, PR); MIX /= np.bincount(RID)[:, None, None]
        n = len(c); hix = np.arange(len(H))[None, :]
        p_at = PR[np.arange(n)[:, None], hix, KS]; m_at = MIX[RID][np.arange(n)[:, None], hix, KS]
        g = (np.log(0.9 * m_at + 0.1 * p_at) - np.log(m_at)).sum(1)
        lp = np.log(p_at).sum(1)
        rows.append(pd.DataFrame({"uid": c["uid"].to_numpy(), "T": c["T"].to_numpy(), "g": g, "lp": lp}))
    print("date", ds, len(c), flush=True)
    d += timedelta(days=1)
R = pd.concat(rows, ignore_index=True)
print("rows", len(R))
out = []
for b, gb in bl.groupby("B"):
    cr = gb.set_index("uid")["credit"].astype(float)
    rec = {"block": datetime.fromtimestamp(b, timezone.utc).strftime("%m-%d %a %HZ"), "keys": len(cr)}
    for s in (-36, -24, -12, 0, 12):
        w = R[(R["T"] >= b + s * 3600) & (R["T"] < b + (s + 12) * 3600)]
        if len(w) == 0:
            continue
        pg = w.groupby("uid")["g"].sum()
        j = pd.concat([cr, pg], axis=1, join="inner")
        if len(j) > 10:
            rec[f"r{s:+d}"] = j.corr(method="spearman").iloc[0, 1]
            rec[f"top{s:+d}"] = int(pg.idxmax())
    rec["win"] = int(cr.idxmax())
    out.append(rec)
O = pd.DataFrame(out)
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 30)
print("Spearman corr(published block credit, proxy gain on rounds starting in [B+s, B+s+12h)) by shift s (hours); top = best key by proxy")
print(O.round(3).to_string())
print("mean:", O[[c for c in O.columns if c.startswith("r")]].mean().round(3).to_dict())
print("winner = proxy top:", {c: float((O[c] == O["win"]).mean()) for c in O.columns if c.startswith("top")})
print("done")
