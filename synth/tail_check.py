"""Calibration of the field in the tails: how often does the scored outcome land in each z bin, versus how much
probability the miners (on average, and the median miner) put there? (public binned counts + scored prices)
A bin where outcomes land far more often than the field expects is where a better-calibrated forecast earns credit.
Env: COMP (1h | 24h), DAYS.
"""
import io, os, time, urllib.request
from datetime import datetime, timedelta, timezone
import numpy as np, pandas as pd, pyarrow.parquet as pq

B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"
COMP = os.environ.get("COMP", "1h")
DAYS = os.environ.get("DAYS", ",".join(f"2026-12-{d:02d}" for d in range(6, 19))).split(",")
H = [5, 15, 30, 60] if COMP == "1h" else [5, 30, 180, 1440]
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


cnt = pd.concat([rpq(f"bx_pot_credit/binned/competition={COMP}/date={d}/counts.parquet") for d in DAYS], ignore_index=True)
cnt["T"] = unix(cnt["start_time"])
px = []
t = datetime.fromisoformat(DAYS[0]).replace(tzinfo=timezone.utc)
end = datetime.fromisoformat(DAYS[-1]).replace(tzinfo=timezone.utc) + timedelta(days=1, hours=3 if COMP == "1h" else 27)
while t < end:
    try:
        p = rpq(f"prices/date={t:%Y-%m-%d}/hour={t:%H}/prices.parquet")
        px.append(p[p["competition"].astype(str) == COMP][["asset", "start_time", "grid_ts", "price"]])
    except Exception:
        pass
    t += timedelta(hours=1)
px = pd.concat(px, ignore_index=True)
px["T"], px["G"] = unix(px["start_time"]), unix(px["grid_ts"])
P = px.drop_duplicates(["asset", "T", "G"]).set_index(["asset", "T", "G"])["price"].astype(float)
sig = cnt.groupby(["asset", "T"])["sigma"].first()
ks = {}
for (a, T), s in sig.items():
    try:
        p0 = P[(a, T, T)]
        ks[(a, T)] = np.searchsorted(EDGES, [np.log(P[(a, T, T + h * 60)] / p0) / (s * np.sqrt(h / 60)) for h in H], side="right")
    except KeyError:
        pass
cnt = cnt[[k in ks for k in zip(cnt["asset"], cnt["T"])]].reset_index(drop=True)
groups = [("1h", CRYPTO)] if COMP == "1h" else [("24h_crypto", CRYPTO), ("24h_eq", None)]
for pot, assets in groups:
    sub = cnt[cnt["asset"].isin(CRYPTO)] if assets else cnt[~cnt["asset"].isin(CRYPTO)]
    rounds = sub.drop_duplicates(["asset", "T"])[["asset", "T"]]
    print(f"\n######## {pot}: {len(rounds)} rounds, {len(sub)} forecasts")
    for hi, h in enumerate(H):
        K = np.array([ks[(a, T)][hi] for a, T in zip(rounds["asset"], rounds["T"])])
        real = np.bincount(K, minlength=32) / len(K)
        C = sub[[f"h{h}_b{b:02d}" for b in range(32)]].to_numpy(float)
        pr = (C + 0.5) / (sub["n"].to_numpy(float)[:, None] + 16.0)
        mean_p = pr.mean(0)
        med_p = np.median(pr, 0)
        q90_p = np.quantile(pr, 0.9, 0)
        tail = lambda v: float(v[[0, 1, 30, 31]].sum())
        mid = lambda v: float(v[13:19].sum())
        print(f"h{h:<5d} |z|>=5.6: realised {tail(real):.4f}  field mean {tail(mean_p):.4f}  median-miner {tail(med_p):.4f}  90th-pct-miner {tail(q90_p):.4f} | "
              f"|z|<1.2: realised {mid(real):.3f} field mean {mid(mean_p):.3f} median {mid(med_p):.3f}")
        if hi in (0, len(H) - 1):
            print("   bins 0..5   realised", np.round(real[:6], 4), " field mean", np.round(mean_p[:6], 4))
            print("   bins 26..31 realised", np.round(real[26:], 4), " field mean", np.round(mean_p[26:], 4))
        by_asset = {}
        for a in sorted(rounds["asset"].unique()):
            Ka = K[rounds["asset"].to_numpy() == a]
            by_asset[a] = round(float(np.isin(Ka, [0, 1, 30, 31]).mean()), 4)
        print("   realised |z|>=5.6 share by asset:", by_asset)
