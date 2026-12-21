"""Live vs replay context for the equity-type 24h assets. Live feeds Hyperliquid 1-minute trade closes (xyz:* perps,
px1m backfill for older minutes); the replay feeds the scorer's public px1m. Part 1: 1-minute return sd on weekend vs
weekday minutes in both sources (same minutes). Part 2: for the rounds of DAY (Saturday by default), our dep forecast
built from each context, binned in z with the published sigma: raw sd of the end points in z (no smoothing) and the
smoothed-bin sd, against our live counts (uid 18) for the same rounds."""
import io, json, os, sys, time, urllib.request
from datetime import datetime, timezone
import numpy as np, pandas as pd, pyarrow.parquet as pq

sys.path.insert(0, "synth")
import modeling as M

B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"
HL = "https://api.hyperliquid.xyz/info"
HL_MAP = {"XAU": "xyz:GOLD", "NVDAX": "xyz:NVDA", "TSLAX": "xyz:TSLA", "AAPLX": "xyz:AAPL", "GOOGLX": "xyz:GOOGL",
          "SP500": "xyz:SP500", "SPCX": "xyz:SPCX", "WTIOIL": "xyz:CL"}
DAY = os.environ.get("DAY", "2026-12-19")
H = [5, 30, 180, 1440]
EDGES = np.arange(-6.0, 6.0001, 0.4)
CEN = np.concatenate([[-6.2], (EDGES[:-1] + EDGES[1:]) / 2, [6.2]])


def raw(url, data=None):
    for i in range(4):
        try:
            req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
            return urllib.request.urlopen(req, timeout=120).read()
        except Exception as e:
            err = e; time.sleep(3)
    raise err


rpq = lambda rel: pq.read_table(io.BytesIO(raw(B + rel))).to_pandas()


def unix(col):
    if np.issubdtype(col.dtype, np.number):
        v = col.astype("int64"); return v // 1000 if v.median() > 1e11 else v
    return (pd.to_datetime(col, utc=True).astype("int64") // 10**9).astype("int64")


px = rpq("bx_pot_credit/px1m.parquet")
px["t"] = unix(px["minute_ts"])
PX = {a: pd.Series(g["close"].astype(float).to_numpy(), index=pd.to_datetime(g["t"].to_numpy(), unit="s", utc=True)).sort_index()
      for a, g in px.groupby("asset") if a in HL_MAP}
now = int(time.time() * 1000)
HLC = {}
for a, coin in HL_MAP.items():
    try:
        body = json.dumps({"type": "candleSnapshot", "req": {"coin": coin, "interval": "1m", "startTime": now - 5000 * 60000, "endTime": now}}).encode()
        rows = json.loads(raw(HL, body))
        HLC[a] = pd.Series({pd.Timestamp(r["t"], unit="ms", tz="UTC"): float(r["c"]) for r in rows}).sort_index()
    except Exception as e:
        print("HL fail", a, repr(e)[:150])

print("=== Part 1: 1-minute log-return sd x1e4 on the same minutes (px1m = scorer, HL = live trade closes)")
rec = []
for a in HL_MAP:
    if a not in HLC or a not in PX:
        continue
    j = pd.concat([PX[a].rename("px"), HLC[a].rename("hl")], axis=1).dropna()
    r = np.log(j).diff().dropna()
    cl = M._closed(r.index, a)
    clj = M._closed(j.index, a)
    gap = np.abs(np.log(j["hl"] / j["px"]).to_numpy()) * 1e4
    for name, m, mj in (("closed", cl, clj), ("open", ~cl, ~clj)):
        if m.sum() < 60:
            continue
        rr = r[m]
        rec.append(dict(asset=a, part=name, minutes=int(m.sum()), sd_px=rr["px"].std() * 1e4, sd_hl=rr["hl"].std() * 1e4,
                        zero_px=(rr["px"] == 0).mean(), zero_hl=(rr["hl"] == 0).mean(), corr=rr["px"].corr(rr["hl"]),
                        lvl_gap_bp=float(np.median(gap[mj]))))
R = pd.DataFrame(rec)
R["ratio_hl_px"] = R["sd_hl"] / R["sd_px"]
print(R.round(3).to_string())
print("span", min(s.index[0] for s in HLC.values()), "..", max(s.index[-1] for s in HLC.values()))

print(f"\n=== Part 2: rounds of {DAY}, dep forecast from each context vs live uid 18 counts (z units, published sigma)")
cnt = rpq(f"bx_pot_credit/binned/competition=24h/date={DAY}/counts.parquet")
cnt = cnt[cnt["asset"].isin(list(HL_MAP))].copy(); cnt["T"] = unix(cnt["start_time"])
ours = cnt[cnt["uid"] == 18]
cols = [[f"h{h}_b{b:02d}" for b in range(32)] for h in H]


def bin_sd(counts, n):
    pr = (counts + 0.5) / (n + 16.0)
    mu = pr @ CEN
    return np.sqrt(max(pr @ CEN ** 2 - mu ** 2, 1e-9))


def sim_stats(a, T, s, ctx):
    out = M.simulate(a, datetime.fromtimestamp(T, timezone.utc).isoformat(), 300, 86400, 1000, ctx.to_frame("close"), seed=T % (2**31))
    p = np.array(out[2:])
    res = []
    for h in H:
        z = np.log(p[:, h // 5] / p[:, 0]) / (s * np.sqrt(h / 60))
        k = np.bincount(np.searchsorted(EDGES, z, side="right"), minlength=32)[:32].astype(float)
        res.append((z.std(), bin_sd(k, len(z))))
    return res


rows = []
for _, r in ours.sort_values(["T", "asset"]).iterrows():
    a, T, s = r["asset"], int(r["T"]), float(r["sigma"])
    if (T // 3600) % 3:            # every third hour is enough
        continue
    t0 = pd.Timestamp(T, unit="s", tz="UTC")
    c_px = PX[a][(PX[a].index > t0 - pd.Timedelta(days=30)) & (PX[a].index <= t0 - pd.Timedelta(seconds=180))]
    rec = dict(asset=a, start=f"{t0:%a %H:%M}")
    for hi, h in enumerate(H):
        rec[f"live{h}"] = bin_sd(r[cols[hi]].to_numpy(float), float(r["n"]))
    try:
        st = sim_stats(a, T, s, c_px)
        for hi, h in enumerate(H):
            rec[f"rep{h}"] = st[hi][1]; rec[f"repraw{h}"] = st[hi][0]
    except Exception as e:
        rec["err_px"] = repr(e)[:80]
    if a in HLC and HLC[a].index[0] < t0 - pd.Timedelta(hours=12):
        h_ = HLC[a][HLC[a].index <= t0 - pd.Timedelta(seconds=60)]
        old = PX[a][(PX[a].index < h_.index[0]) & (PX[a].index > t0 - pd.Timedelta(days=30))]
        old = old * (float(h_.iloc[0]) / float(old.iloc[-1]))
        c_hl = pd.concat([old, h_]).sort_index()
        try:
            st = sim_stats(a, T, s, c_hl)
            for hi, h in enumerate(H):
                rec[f"hl{h}"] = st[hi][1]; rec[f"hlraw{h}"] = st[hi][0]
        except Exception as e:
            rec["err_hl"] = repr(e)[:80]
    rows.append(rec)
D = pd.DataFrame(rows)
pd.set_option("display.width", 260); pd.set_option("display.max_columns", 40); pd.set_option("display.max_rows", 200)
print("binned sd (same smoothing as the scorer's counts): live = our pushed forecast, rep = replay context, hl = live-like context; raw = unbinned z sd")
print(D.round(2).to_string())
print("\nmean by horizon:")
print(D[[c for c in D.columns if c[:3] in ("liv", "rep", "hl1", "hl3", "hl5", "hlr")]].mean().round(3).to_string())
print("done")
