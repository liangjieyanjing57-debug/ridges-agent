"""24h_eq calibration by day: realised |z| vs the field mixture's spread (all keys), per horizon and start-hour block,
and the pot leader's width/gain. Tells whether the field (and the house sigma) is too narrow persistently."""
import io, time, urllib.request
from datetime import datetime, timezone, timedelta
import numpy as np, pandas as pd, pyarrow.parquet as pq
B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"
H = [5, 30, 180, 1440]; EDGES = np.arange(-6.0, 6.0001, 0.4)
CEN = np.concatenate([[-6.2], (EDGES[:-1] + EDGES[1:]) / 2, [6.2]])
CRYPTO = {"BTC", "ETH", "SOL", "XRP", "HYPE"}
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
out = []
d = datetime(2026, 12, 1, tzinfo=timezone.utc)
while d <= datetime(2026, 12, 18, tzinfo=timezone.utc):
    ds = f"{d:%Y-%m-%d}"
    try:
        c = rpq(f"bx_pot_credit/binned/competition=24h/date={ds}/counts.parquet")
    except Exception as e:
        print("no counts", ds, type(e).__name__); d += timedelta(days=1); continue
    c = c[~c["asset"].isin(CRYPTO)].reset_index(drop=True); c["T"] = unix(c["start_time"])
    px = []
    for k in range(24 + 27):
        t = d + timedelta(hours=k)
        try:
            p = rpq(f"prices/date={t:%Y-%m-%d}/hour={t:%H}/prices.parquet"); px.append(p[p["competition"].astype(str) == "24h"][["asset", "start_time", "grid_ts", "price"]])
        except Exception: pass
    px = pd.concat(px, ignore_index=True); px["T"], px["G"] = unix(px["start_time"]), unix(px["grid_ts"])
    P = px.drop_duplicates(["asset", "T", "G"]).set_index(["asset", "T", "G"])["price"].astype(float)
    sig = c.groupby(["asset", "T"])["sigma"].first(); zr = {}
    for (a, T), s in sig.items():
        try:
            p0 = P[(a, T, T)]; zr[(a, T)] = np.array([np.log(P[(a, T, T + h * 60)] / p0) / (s * np.sqrt(h / 60)) for h in H])
        except KeyError: pass
    c = c[[k in zr for k in zip(c["asset"], c["T"])]].reset_index(drop=True)
    if c.empty: d += timedelta(days=1); continue
    cols = [[f"h{h}_b{b:02d}" for b in range(32)] for h in H]
    PR = np.stack([(c[cc].to_numpy(float) + 0.5) / (c["n"].to_numpy(float)[:, None] + 16.0) for cc in cols], axis=1)
    c["rid"] = c.groupby(["asset", "T"]).ngroup()
    MIX = np.zeros((c["rid"].max() + 1, len(H), 32)); np.add.at(MIX, c["rid"].to_numpy(), PR); MIX /= np.bincount(c["rid"].to_numpy())[:, None, None]
    msd = np.sqrt(np.maximum(MIX @ CEN ** 2 - (MIX @ CEN) ** 2, 1e-9))
    rk = c.drop_duplicates("rid").sort_values("rid")
    Z = np.array([zr[(a, T)] for a, T in zip(rk["asset"], rk["T"])])
    hb = (pd.to_datetime(rk["T"], unit="s", utc=True).dt.hour.to_numpy() // 6) * 6
    for b in (0, 6, 12, 18):
        m = hb == b
        if m.sum() == 0: continue
        r = {"day": ds, "dow": d.strftime("%a"), "hb": b, "n": int(m.sum())}
        for hi, h in enumerate(H):
            r[f"rmsz{h}"] = float(np.sqrt(np.mean(Z[m, hi] ** 2))); r[f"fsd{h}"] = float(np.mean(msd[m, hi]))
        u = c[(c["uid"] == 118) & np.isin(c["rid"], rk["rid"].to_numpy()[m])]
        if len(u):
            iu = u.index.to_numpy(); sdu = np.sqrt(np.maximum(PR[iu] @ CEN ** 2 - (PR[iu] @ CEN) ** 2, 1e-9))
            r["u118_sdr1440"] = float(np.mean(sdu[:, -1] / msd[u["rid"].to_numpy(), -1]))
        out.append(r)
    print("done", ds, flush=True)
    d += timedelta(days=1)
df = pd.DataFrame(out)
df["ratio1440"] = df["rmsz1440"] / df["fsd1440"]; df["ratio180"] = df["rmsz180"] / df["fsd180"]; df["ratio5"] = df["rmsz5"] / df["fsd5"]
print(df[["day", "dow", "hb", "n", "rmsz5", "fsd5", "rmsz180", "fsd180", "rmsz1440", "fsd1440", "ratio5", "ratio180", "ratio1440", "u118_sdr1440"]].round(2).to_string())
print("\nby start-hour block (all days):"); print(df.groupby("hb")[["ratio5", "ratio180", "ratio1440", "u118_sdr1440"]].median().round(2).to_string())
print("\nby weekday (all blocks):"); print(df.groupby("dow")[["ratio1440", "u118_sdr1440"]].median().round(2).to_string())
