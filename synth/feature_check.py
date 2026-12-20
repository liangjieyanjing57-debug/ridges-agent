"""Do non-close data carry information about the scored outcome beyond the house sigma? (public data only)

For every 1h-competition stride round of DAYS: realised z at h5/h15/h60 (scored price grid, house sigma),
and features known before the deadline, at two cutoffs (last closed candle opening at T-3 min = today, T-2 min = fresher):
  Binance (BTC ETH SOL XRP): 1-min OHLC range vol (Parkinson) vs close-to-close vol over 15/60 min, volume and
  trade-count ratio (15 min vs 24 h), taker buy share over 5/15 min, last 1/3/5-min returns;
  Hyperliquid (HYPE, scorer closes): last known 1/2/3-min returns (settlement = median of closes t-2..t+2).
Reports Spearman correlations of log z^2 (vol information) and of z (direction) with each feature, by asset group.
"""
import io, json, os, time, urllib.request
from datetime import datetime, timedelta, timezone
import numpy as np, pandas as pd, pyarrow.parquet as pq

B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"
DAYS = os.environ.get("DAYS", ",".join(f"2026-12-{d:02d}" for d in range(6, 19))).split(",")
BIN = os.environ.get("BINANCE_API_HOST", "https://data-api.binance.vision")
H = [5, 15, 60]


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


rounds = rpq("bx_pot_credit/rounds.parquet")
rounds = rounds[rounds["competition"] == "1h"].copy()
rounds["T"] = unix(rounds["start_time"])
d0 = int(datetime.fromisoformat(DAYS[0]).replace(tzinfo=timezone.utc).timestamp())
d1 = int(datetime.fromisoformat(DAYS[-1]).replace(tzinfo=timezone.utc).timestamp()) + 86400
rounds = rounds[(rounds["T"] >= d0) & (rounds["T"] < d1) & (rounds["T"] % 900 == 0) & rounds["sigma"].notna()]
px = []
t = datetime.fromtimestamp(d0, timezone.utc)
while t.timestamp() < d1 + 7200:
    try:
        p = rpq(f"prices/date={t:%Y-%m-%d}/hour={t:%H}/prices.parquet")
        p = p[p["competition"].astype(str) == "1h"][["asset", "start_time", "grid_ts", "price"]]
        px.append(p)
    except Exception:
        pass
    t += timedelta(hours=1)
px = pd.concat(px, ignore_index=True)
px["T"], px["G"] = unix(px["start_time"]), unix(px["grid_ts"])
P = px.drop_duplicates(["asset", "T", "G"]).set_index(["asset", "T", "G"])["price"].astype(float)

kl = {}
for a in ("BTC", "ETH", "SOL", "XRP"):
    out, s = [], (d0 - 2 * 86400) * 1000
    while s < d1 * 1000:
        k = json.load(urllib.request.urlopen(f"{BIN}/api/v3/klines?symbol={a}USDT&interval=1m&startTime={s}&endTime={d1 * 1000}&limit=1000", timeout=60))
        if not k:
            break
        out += [(r[0] // 1000, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]), int(r[8]), float(r[9])) for r in k]
        s = k[-1][0] + 60_000
    kl[a] = pd.DataFrame(out, columns=["t", "o", "h", "l", "c", "v", "n", "tb"]).set_index("t").sort_index()
hl = rpq("bx_pot_credit/px1m.parquet"); hl["t"] = unix(hl["minute_ts"])
hype = hl[hl["asset"] == "HYPE"].set_index("t")["close"].astype(float).sort_index()

rows = []
for a, T, sg in rounds[["asset", "T", "sigma"]].itertuples(index=False):
    try:
        p0 = P[(a, T, T)]
        z = [np.log(P[(a, T, T + h * 60)] / p0) / (sg * np.sqrt(h / 60)) for h in H]
    except KeyError:
        continue
    for cut in (3, 2):
        last = T - cut * 60  # open time of the last closed candle
        f = {"asset": a, "T": T, "cut": cut, **{f"z{h}": z[i] for i, h in enumerate(H)}}
        if a in kl:
            d = kl[a].loc[last - 1440 * 60:last]
            if len(d) < 1000:
                continue
            lr = np.diff(np.log(d["c"].to_numpy()))
            pk = (np.log(d["h"] / d["l"]).to_numpy() ** 2) / (4 * np.log(2))
            day_cc = np.mean(lr ** 2)
            for w in (15, 60):
                f[f"cc{w}"] = np.log(np.mean(lr[-w:] ** 2) / day_cc + 1e-9)
                f[f"pk{w}"] = np.log(np.mean(pk[-w:]) / np.mean(pk) + 1e-9)
            f["pk_minus_cc15"] = f["pk15"] - f["cc15"]
            f["vol15"] = np.log(d["v"].iloc[-15:].mean() / d["v"].mean())
            f["trades15"] = np.log(d["n"].iloc[-15:].mean() / d["n"].mean())
            for w in (5, 15):
                f[f"taker{w}"] = d["tb"].iloc[-w:].sum() / max(d["v"].iloc[-w:].sum(), 1e-12) - 0.5
            c = d["c"].to_numpy()
            for w in (1, 3, 5):
                f[f"ret{w}"] = np.log(c[-1] / c[-1 - w]) / (sg * np.sqrt(w / 60))
        elif a == "HYPE":
            c = hype.loc[last - 30 * 60:last].to_numpy()
            if len(c) < 10:
                continue
            for w in (1, 2, 3):
                f[f"ret{w}"] = np.log(c[-1] / c[-1 - w]) / (sg * np.sqrt(w / 60))
            lr = np.diff(np.log(hype.loc[last - 1440 * 60:last].to_numpy()))
            f["cc15"] = np.log(np.mean(lr[-15:] ** 2) / np.mean(lr ** 2) + 1e-9)
        rows.append(f)
D = pd.DataFrame(rows)
print("rows", len(D), D.groupby(["asset", "cut"]).size().to_dict())
for grp, G in (("binance", D[D["asset"] != "HYPE"]), ("HYPE", D[D["asset"] == "HYPE"])):
    for cut in (3, 2):
        g = G[G["cut"] == cut]
        feats = [c for c in g.columns if c not in ("asset", "T", "cut") and not c.startswith("z") and g[c].notna().mean() > 0.9]
        print(f"\n=== {grp}, last closed candle opens at T-{cut} min: {len(g)} rows")
        tab = {}
        for h in H:
            lz2 = np.log(g[f"z{h}"] ** 2 + 0.01)
            tab[f"logz2_h{h}"] = {f: round(float(g[f].rank().corr(lz2.rank())), 3) for f in feats}
            tab[f"z_h{h}"] = {f: round(float(g[f].rank().corr(g[f"z{h}"].rank())), 3) for f in feats}
        print(pd.DataFrame(tab).to_string())
print("\n(n per group ~ rows; |corr| > 2/sqrt(n) is roughly significant)")
