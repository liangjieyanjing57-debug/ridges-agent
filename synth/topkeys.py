"""What do the consistent top-credit SN50 keys forecast differently from us? (public data only)

1. blocks.parquet: per pot, keys ranked by credit over the recent FINAL blocks (sum, median, share of blocks in the top 10).
2. Binned counts of the recent days: for the top keys, the field and our current model (run offline on the same rounds):
   forecast width (sd of z), tail mass P(|z|>3), log score at the realised bin, and the value of adding 10% of the key
   to the field mixture (equal-weight average of every key's KT probabilities) - a cheap stand-in for BX credit -
   split by how big the realised move was, by asset and by hour of day.
Env: COMP (1h | 24h), DAYS (comma list).
"""
import io, json, os, sys, time, urllib.request
from datetime import datetime, timezone
import numpy as np, pandas as pd, pyarrow.parquet as pq

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import modeling  # noqa: E402

B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"
COMP = os.environ.get("COMP", "1h")
DAYS = os.environ.get("DAYS", "2026-12-16,2026-12-17,2026-12-18").split(",")
H = [5, 15, 30, 60] if COMP == "1h" else [5, 30, 180, 1440]
EDGES = np.arange(-6.0, 6.0001, 0.4)
CEN = np.concatenate([[-6.2], (EDGES[:-1] + EDGES[1:]) / 2, [6.2]])
CRYPTO = {"BTC", "ETH", "SOL", "XRP", "HYPE"}
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 30)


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


# ---------- 1. who earns consistently ----------
bl, meta = rpq("bx_pot_credit/blocks.parquet"), rpq("bx_pot_credit/blocks_meta.parquet")
final = meta[meta["status"].astype(str).str.upper().str.startswith("FINAL")][["pot", "block_start"]]
bl = bl.merge(final, on=["pot", "block_start"])
TOP = {}
for pot, g in bl.groupby("pot"):
    if (pot == "1h") != (COMP == "1h"):
        continue
    last = sorted(g["block_start"].unique())[-20:]
    g = g[g["block_start"].isin(last)].copy()
    g["rk"] = g.groupby("block_start")["credit"].rank(ascending=False)
    s = g.groupby("uid").agg(n=("credit", "size"), total=("credit", "sum"), med=("credit", "median"),
                             top10=("rk", lambda r: float((r <= 10).mean())), pos=("credit", lambda c: float((c > 0).mean())))
    s = s[s["n"] >= len(last) * 0.7].sort_values("total", ascending=False)
    print(f"\n=== {pot}: last {len(last)} FINAL blocks; consistent earners (present in >=70% of blocks)")
    print(s.head(12).round(3).to_string())
    TOP[pot] = [int(u) for u in s.head(6).index]

# ---------- 2. forecasts on recent days ----------
cnt = pd.concat([rpq(f"bx_pot_credit/binned/competition={COMP}/date={d}/counts.parquet") for d in DAYS], ignore_index=True)
cnt["T"] = unix(cnt["start_time"])
px = []
d0 = datetime.fromisoformat(DAYS[0]); nh = 24 * len(DAYS) + (3 if COMP == "1h" else 27)
for k in range(nh):
    t = datetime.fromtimestamp(d0.replace(tzinfo=timezone.utc).timestamp() + 3600 * k, timezone.utc)
    try:
        p = rpq(f"prices/date={t:%Y-%m-%d}/hour={t:%H}/prices.parquet")
        px.append(p[p["competition"].astype(str) == COMP][["asset", "start_time", "grid_ts", "price"]])
    except Exception:
        pass
px = pd.concat(px, ignore_index=True)
px["T"], px["G"] = unix(px["start_time"]), unix(px["grid_ts"])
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
KS = np.array([np.searchsorted(EDGES, zr[k], side="right") for k in zip(cnt["asset"], cnt["T"])])
ZR = np.array([zr[k] for k in zip(cnt["asset"], cnt["T"])])
cols = [[f"h{h}_b{b:02d}" for b in range(32)] for h in H]
PR = np.stack([(cnt[c].to_numpy(float) + 0.5) / (cnt["n"].to_numpy(float)[:, None] + 16.0) for c in cols], axis=1)  # rows x H x 32
cnt["rid"] = cnt.groupby(["asset", "T"]).ngroup()
MIX = np.zeros((cnt["rid"].max() + 1, len(H), 32))
np.add.at(MIX, cnt["rid"].to_numpy(), PR)
MIX /= np.bincount(cnt["rid"].to_numpy())[:, None, None]
rid_of = dict(zip(zip(cnt["asset"], cnt["T"]), cnt["rid"]))
print("rows", len(cnt), "rounds", len(rid_of))


def feats(pr, rid, ks, z):
    """pr: n x H x 32 probabilities -> per-row, per-horizon features."""
    n = len(pr)
    p_at = pr[np.arange(n)[:, None], np.arange(len(H))[None, :], ks]
    m_at = MIX[rid][np.arange(n)[:, None], np.arange(len(H))[None, :], ks]
    mu = pr @ CEN
    sd = np.sqrt(np.maximum(pr @ CEN ** 2 - mu ** 2, 1e-9))
    tail = pr[:, :, :8].sum(2) + pr[:, :, 24:].sum(2)  # |z| > 3.2 roughly
    gain = np.log(0.9 * m_at + 0.1 * p_at) - np.log(m_at)
    return dict(ls=np.log(p_at), sd=sd, tail=tail, gain=gain, az=np.abs(z))


def summarise(name, f, assets, Ts):
    out = {}
    for hi, h in enumerate(H):
        az = f["az"][:, hi]
        bucket = np.where(az < 1, "quiet<1", np.where(az < 2, "mid1-2", "big>2"))
        df = pd.DataFrame({"gain": f["gain"][:, hi], "ls": f["ls"][:, hi], "sd": f["sd"][:, hi], "tail": f["tail"][:, hi], "b": bucket})
        out[h] = dict(gain=df["gain"].mean(), ls=df["ls"].mean(), sd=df["sd"].mean(), tail=df["tail"].mean(),
                      **{f"gain_{k}": v for k, v in df.groupby("b")["gain"].mean().items()})
    return pd.DataFrame(out).T.round(4)


pots = ["1h"] if COMP == "1h" else ["24h_crypto", "24h_eq"]
for pot in pots:
    sub = cnt[cnt["asset"].isin(CRYPTO) == (pot != "24h_eq")]
    idx = sub.index.to_numpy()
    print(f"\n######## {pot}: field (all keys) ########")
    fa = feats(PR[idx], sub["rid"].to_numpy(), KS[idx], ZR[idx])
    print(summarise("field", fa, None, None).to_string())
    print("realised |z| bucket share by h:", {h: dict(pd.Series(np.where(fa['az'][:, i] < 1, 'q', np.where(fa['az'][:, i] < 2, 'm', 'b'))).value_counts(normalize=True).round(3)) for i, h in enumerate(H)})
    for u in TOP.get(pot, [])[:5] + [18]:
        su = sub[sub["uid"] == u]
        if len(su) < 50:
            print(f"uid {u}: {len(su)} rows (too few)"); continue
        iu = su.index.to_numpy()
        f = feats(PR[iu], su["rid"].to_numpy(), KS[iu], ZR[iu])
        print(f"\n--- uid {u} ({'ours, live' if u == 18 else 'top earner'}): {len(su)} rows")
        print(summarise(str(u), f, None, None).to_string())
        # width relative to the field on the same rows, by hour of day (UTC)
        hr = pd.to_datetime(su["T"], unit="s", utc=True).dt.hour.to_numpy()
        rel = f["sd"][:, -1] / np.array([np.median(fa["sd"][sub["rid"].to_numpy() == r, -1]) for r in su["rid"]])
        print("  sd vs field median (longest h) by UTC hour block:", pd.Series(rel).groupby(hr // 4 * 4).mean().round(3).to_dict())

    # our current model offline on the same rounds
    rounds = sorted({(a, T) for a, T in zip(sub["asset"], sub["T"])})
    if pot == "24h_eq" or COMP == "24h":
        tl, ti = 86400, 300
    else:
        tl, ti = 3600, 60
    hl = rpq("bx_pot_credit/px1m.parquet"); hl["t"] = unix(hl["minute_ts"])
    closes = {a: pd.Series(g["close"].astype(float).to_numpy(), index=g["t"].to_numpy()).sort_index() for a, g in hl.groupby("asset")}
    BIN = os.environ.get("BINANCE_API_HOST", "https://data-api.binance.vision")
    t_end = max(T for _, T in rounds) + 60; t_beg = min(T for _, T in rounds) - 31 * 86400
    for a in ("BTC", "ETH", "SOL", "XRP"):
        if pot == "24h_eq":
            break
        out, s = [], t_beg * 1000
        while s < t_end * 1000:
            k = json.load(urllib.request.urlopen(f"{BIN}/api/v3/klines?symbol={a}USDT&interval=1m&startTime={s}&endTime={t_end * 1000}&limit=1000", timeout=60))
            if not k:
                break
            out += [(r[0] // 1000, float(r[4])) for r in k]; s = k[-1][0] + 60_000
        closes[a] = pd.Series(dict(out)).sort_index()
    prs, rids, kss, zs = [], [], [], []
    for a, T in rounds:
        c = closes.get(a)
        if c is None:
            continue
        ctx = c[(c.index > T - 30 * 86400) & (c.index <= T - 180)]
        if len(ctx) < 1000:
            continue
        ctx = ctx.copy(); ctx.index = pd.to_datetime(ctx.index, unit="s", utc=True)
        o = modeling.simulate(a, datetime.fromtimestamp(T, timezone.utc).isoformat(), ti, tl, 1000, ctx, seed=T % (2**31))
        lp = np.log(np.array(o[2:])); lp = lp - lp[:, [0]]
        pr = []
        for h in H:
            r = lp[:, h // (ti // 60)] / (sig[(a, T)] * np.sqrt(h / 60))
            pr.append((np.bincount(np.searchsorted(EDGES, r, side="right"), minlength=32) + 0.5) / 1016.0)
        prs.append(pr); rids.append(rid_of[(a, T)]); kss.append(np.searchsorted(EDGES, zr[(a, T)], side="right")); zs.append(zr[(a, T)])
    f = feats(np.array(prs), np.array(rids), np.array(kss), np.array(zs))
    print(f"\n--- our CURRENT model offline: {len(prs)} rows")
    print(summarise("ours", f, None, None).to_string())
