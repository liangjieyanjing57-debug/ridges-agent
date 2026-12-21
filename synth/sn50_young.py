"""Who are the young (<14 d) SN50 keys that already earn >= $62/day, where does their credit come from,
and how do their forecasts differ from ours and from the field? Public data only.

Part A: current.parquet (per uid x pot credit, ramp, debt, contribution), blocks.parquet (per-block credit),
        latest/leaderboard.json (push coverage). Pay $/day = contribution share x MINER_USD (env, from the chain scan).
Part B: binned counts of DAYS for COMP in (1h, 24h): per key and per asset, forecast width vs field, tail mass,
        mean log score at the realised bin, and the gain from adding 10% of the key to the field mixture,
        split by realised |z| bucket and asset.
"""
import io, json, os, time, urllib.request
from datetime import datetime, timezone
import numpy as np, pandas as pd, pyarrow.parquet as pq

B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"
MINER_USD = float(os.environ.get("MINER_USD", "2711"))
DAYS = os.environ.get("DAYS", "2026-12-17,2026-12-18,2026-12-19").split(",")
OURS = 18
pd.set_option("display.width", 260); pd.set_option("display.max_columns", 40); pd.set_option("display.max_rows", 200)


def raw(rel):
    for i in range(3):
        try:
            return urllib.request.urlopen(B + rel, timeout=300).read()
        except Exception as e:
            err = e; time.sleep(3)
    raise err


rpq = lambda rel: pq.read_table(io.BytesIO(raw(rel))).to_pandas()


def unix(col):
    if np.issubdtype(col.dtype, np.number):
        v = col.astype("int64"); return v // 1000 if v.median() > 1e11 else v
    return (pd.to_datetime(col, utc=True).astype("int64") // 10**9).astype("int64")


# ---------------- Part A ----------------
cur = rpq("bx_pot_credit/current.parquet")
print("current cols", list(cur.columns))
blk_now = int(cur["chain_block"].max()) if "chain_block" in cur.columns else None
cur["age_d"] = (blk_now - cur["reg_block"].astype(int)) / 7200.0 if blk_now else np.nan
tot = cur.groupby("uid").agg(contrib=("contribution", "sum"), age_d=("age_d", "first"),
                             hotkey=("hotkey", "first") if "hotkey" in cur.columns else ("uid", "first"))
tot["usd_day"] = tot["contrib"] / tot["contrib"].sum() * MINER_USD
tot = tot.sort_values("usd_day", ascending=False)
print("\n=== top 25 by pay ($/day), with registration age")
print(tot.head(25).round(3).to_string())
young = tot[(tot["age_d"] < 14) & (tot["usd_day"] >= 62)]
print("\n=== YOUNG (<14 d) keys at >= $62/day:", len(young))
print(young.round(3).to_string())
Y = [int(u) for u in young.index]
REF = [int(u) for u in tot.index[:3] if int(u) not in Y]
KEYS = Y + REF + [OURS]
pv = cur[cur["uid"].isin(KEYS)].pivot_table(index="uid", columns="pot", values=["credit_trailing", "debt", "ramp", "contribution"], aggfunc="first")
print("\n=== per pot: credit_trailing / debt / ramp / contribution")
print(pv.round(3).to_string())

bl, meta = rpq("bx_pot_credit/blocks.parquet"), rpq("bx_pot_credit/blocks_meta.parquet")
final = meta[meta["status"].astype(str).str.upper().str.startswith("FINAL")][["pot", "block_start"]]
bl = bl.merge(final, on=["pot", "block_start"])
for pot, g in bl.groupby("pot"):
    last = sorted(g["block_start"].unique())[-12:]
    piv = g[g["block_start"].isin(last) & g["uid"].isin(KEYS)].pivot_table(index="block_start", columns="uid", values="credit", aggfunc="sum")
    print(f"\n=== {pot}: credit per FINAL block (last 12), young keys first, then leaders, then ours")
    print(piv.reindex(columns=[k for k in KEYS if k in piv.columns]).round(3).to_string())

try:
    lb = json.loads(raw("latest/leaderboard.json"))
    rows = None
    def walk(x):
        global rows
        if isinstance(x, list) and x and isinstance(x[0], dict) and "uid" in x[0]:
            if rows is None or len(x) > len(rows): rows = x
        elif isinstance(x, dict):
            for v in x.values(): walk(v)
    walk(lb)
    cov = pd.DataFrame(rows)
    keep = [c for c in cov.columns if "coverage" in c or c in ("uid", "hotkey")]
    cc = cov[cov["uid"].isin(KEYS)][keep]
    print("\n=== push coverage columns:", keep)
    print(cc.to_string())
    covcols = [c for c in keep if "coverage" in c]
    for c in covcols:
        s = pd.to_numeric(cov[c], errors="coerce")
        print(f"field {c}: median {s.median():.3f}, p90 {s.quantile(.9):.3f}, share >0.9 {float((s > 0.9).mean()):.3f}")
except Exception as e:
    print("leaderboard.json err", repr(e)[:200])

# ---------------- Part B ----------------
EDGES = np.arange(-6.0, 6.0001, 0.4)
CEN = np.concatenate([[-6.2], (EDGES[:-1] + EDGES[1:]) / 2, [6.2]])
CRYPTO = {"BTC", "ETH", "SOL", "XRP", "HYPE"}
for COMP in ("1h", "24h"):
    H = [5, 15, 30, 60] if COMP == "1h" else [5, 30, 180, 1440]
    cnt = pd.concat([rpq(f"bx_pot_credit/binned/competition={COMP}/date={d}/counts.parquet") for d in DAYS], ignore_index=True)
    cnt["T"] = unix(cnt["start_time"])
    px = []
    d0 = datetime.fromisoformat(DAYS[0]).replace(tzinfo=timezone.utc)
    for k in range(24 * len(DAYS) + (3 if COMP == "1h" else 27)):
        t = datetime.fromtimestamp(d0.timestamp() + 3600 * k, timezone.utc)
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
    PR = np.stack([(cnt[c].to_numpy(float) + 0.5) / (cnt["n"].to_numpy(float)[:, None] + 16.0) for c in cols], axis=1)
    cnt["rid"] = cnt.groupby(["asset", "T"]).ngroup()
    MIX = np.zeros((cnt["rid"].max() + 1, len(H), 32))
    np.add.at(MIX, cnt["rid"].to_numpy(), PR)
    MIX /= np.bincount(cnt["rid"].to_numpy())[:, None, None]
    n_all = len(cnt)
    mu = PR @ CEN; sd_all = np.sqrt(np.maximum(PR @ CEN ** 2 - mu ** 2, 1e-9))
    field_sd = pd.DataFrame(sd_all, columns=H).groupby(cnt["rid"]).median()
    print(f"\n################ COMP {COMP}: rows {n_all}, rounds {cnt['rid'].nunique()}, days {DAYS}")
    recs = []
    for u in KEYS:
        su = cnt[cnt["uid"] == u]
        if len(su) < 30:
            print(f"uid {u}: {len(su)} rows"); continue
        iu = su.index.to_numpy(); rid = su["rid"].to_numpy(); ks = KS[iu]; z = ZR[iu]; pr = PR[iu]
        n = len(iu)
        p_at = pr[np.arange(n)[:, None], np.arange(len(H))[None, :], ks]
        m_at = MIX[rid][np.arange(n)[:, None], np.arange(len(H))[None, :], ks]
        gain = np.log(0.9 * m_at + 0.1 * p_at) - np.log(m_at)
        sdr = sd_all[iu] / field_sd.loc[rid].to_numpy()
        tail = pr[:, :, :8].sum(2) + pr[:, :, 24:].sum(2)
        mean_z = (pr @ CEN)
        az = np.abs(z)
        for hi, h in enumerate(H):
            for a in sorted(su["asset"].unique()) + ["ALL"]:
                m = np.ones(n, bool) if a == "ALL" else (su["asset"].to_numpy() == a)
                if m.sum() < 5:
                    continue
                b = az[m, hi]
                recs.append(dict(uid=u, h=h, asset=a, n=int(m.sum()), gain=gain[m, hi].mean() * 1000,
                                 g_quiet=gain[m, hi][b < 1].mean() * 1000 if (b < 1).any() else np.nan,
                                 g_mid=gain[m, hi][(b >= 1) & (b < 2)].mean() * 1000 if ((b >= 1) & (b < 2)).any() else np.nan,
                                 g_big=gain[m, hi][b >= 2].mean() * 1000 if (b >= 2).any() else np.nan,
                                 sd_rel=sdr[m, hi].mean(), tail=tail[m, hi].mean(), skew_mean=mean_z[m, hi].mean()))
    R = pd.DataFrame(recs)
    print("gain = mean log-score gain (x1000) from mixing 10% of the key into the field; sd_rel = width / field median width")
    for h in H:
        t = R[(R["h"] == h) & (R["asset"] == "ALL")].set_index("uid")
        print(f"\n-- h={h} all assets"); print(t.drop(columns=["h", "asset"]).round(3).to_string())
    hmax = H[-1]
    t = R[R["h"] == hmax].pivot_table(index="uid", columns="asset", values="gain")
    print(f"\n-- h={hmax}: gain x1000 by asset"); print(t.round(2).to_string())
    t = R[R["h"] == hmax].pivot_table(index="uid", columns="asset", values="sd_rel")
    print(f"\n-- h={hmax}: width vs field by asset"); print(t.round(3).to_string())
print("done")
