"""Binned counts of the PUBLIC raw forecasts (submissions/ is public 25 h 05 min after the start hour), before the daily file
bx_pot_credit/binned appears; same rows, bins and columns as that file and checked against it. Public data only.
Env: COMP 1h|24h, ASSET, DAY YYYY-MM-DD, HOURS a-b, CHECK=1 compares with the daily file."""
import concurrent.futures as cf, io, os, sys, time, urllib.request, urllib.error
import numpy as np, pandas as pd, pyarrow as pa, pyarrow.parquet as pq, pyarrow.fs as pfs, orjson
COMP, ASSET, DAY = os.environ["COMP"], os.environ["ASSET"], os.environ["DAY"]; H0, H1 = [int(x) for x in os.environ.get("HOURS", "0-23").split("-")]
B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"; A24 = ["BTC", "ETH", "SOL", "XRP", "HYPE", "XAU", "SP500", "NVDAX", "GOOGLX", "TSLAX", "AAPLX", "WTIOIL", "SPCX"]
HS, STEP = ([5, 15, 30, 60], 1) if COMP == "1h" else ([5, 30, 180, 1440], 5); IX = [0] + [h // STEP for h in HS]; ED = np.round(np.arange(-6, 6.0001, .4), 10); t0 = time.time()
sec = lambda x: int(pd.Timestamp(x).timestamp()) if isinstance(x, str) else int(x)
r = pd.read_parquet(io.BytesIO(urllib.request.urlopen(B + "bx_pot_credit/rounds.parquet", timeout=120).read())); r = r[(r.competition.astype(str) == COMP) & (r.asset.astype(str) == ASSET) & r.sigma.notna()]; SG = {int(t): float(s) for t, s in zip(r.start_time, r.sigma)}
credit = lambda T: T % 900 == 0 if COMP == "1h" else (T % 3600) // 60 == A24.index(ASSET) % 5
fs = pfs.S3FileSystem(anonymous=True, region="us-east-2"); d0 = int(pd.Timestamp(DAY, tz="UTC").timestamp()); rows, cnt = [], []


def parse(b, s):
    p = orjson.loads(b)["simulation_output"][2:]; x = np.array([[q[i] for i in IX] for q in p], float); c = np.zeros((4, 32), "uint16"); n = 0
    with np.errstate(all="ignore"): z = np.log(x[:, 1:] / x[:, :1]) / (s * np.sqrt(np.array(HS) / 60))
    for j in range(4):
        g = np.isfinite(z[:, j]); c[j] = np.bincount(np.searchsorted(ED, z[g, j], side="right"), minlength=32); n = int(g.sum()) if j == 0 else n
    return n, c


for h in range(H0, H1 + 1):
    want = [T for T in range(d0 + 3600 * h, d0 + 3600 * h + 3600, 60) if credit(T)]; p = f"sn50-validator-test-450480/v1/submissions/competition={COMP}/date={DAY}/hour={h:02d}/asset={ASSET}/part-00000.parquet"
    try: f = fs.open_input_file(p); pf = pq.ParquetFile(f, pre_buffer=True)
    except Exception as e: print(f"hour {h:02d}: not there ({repr(e)[:90]})", flush=True); continue
    md = pf.metadata; k0 = len(rows); used = 0
    if h == H0: print("size MB", round(f.size() / 1e6, 1), "rows", md.num_rows, "row groups", md.num_row_groups, "columns", pf.schema_arrow.names, flush=True)
    for g in range(md.num_row_groups):
        m = pf.read_row_group(g, columns=["uid", "hotkey", "start_time", "counted", "format_validation", "arrival_ts_ns"]).to_pandas(); T = m.start_time.map({x: sec(x) for x in m.start_time.unique()}).to_numpy(); ok = np.isin(T, want) & m.counted.astype(bool).to_numpy()
        if not ok.any(): continue
        used += 1; body = pf.read_row_group(g, columns=["body"]).column("body")
        for i in np.flatnonzero(ok):
            s = SG.get(int(T[i]))
            if s is None: continue
            try: n, c = parse(body[int(i)].as_py(), s)
            except Exception as e: continue                      # format-invalid sends are misses, they have no counts
            if n < 1000 or m.format_validation.iloc[i] not in ("CORRECT", "ok", "OK", True, None, "correct", "valid"): bad = m.format_validation.iloc[i]; 
            rows.append((COMP, ASSET, int(T[i]), pd.Timestamp(int(T[i]), unit="s").strftime("%Y-%m-%dT%H:%M:%SZ"), int(m.uid.iloc[i]), m.hotkey.iloc[i], n, s, str(m.format_validation.iloc[i]), round(int(T[i]) - int(m.arrival_ts_ns.iloc[i]) / 1e9, 2))); cnt.append(c)
    print(f"hour {h:02d}: {len(rows) - k0} forecasts, row groups {used}/{md.num_row_groups}, {time.time() - t0:.0f}s", flush=True)
if not rows: print("nothing"); sys.exit(0)
o = pd.DataFrame(rows, columns=["competition", "asset", "start_time", "start_utc", "uid", "hotkey", "n", "sigma", "fv", "lead"]); print("format:", o.fv.value_counts().to_dict(), "n<1000:", int((o.n < 1000).sum())); C = np.stack(cnt).reshape(len(cnt), 128); cols = [f"h{x}_b{b:02d}" for x in HS for b in range(32)]
o = pd.concat([o, pd.DataFrame(C, columns=cols)], axis=1).drop_duplicates(["asset", "start_time", "hotkey"]).sort_values(["asset", "start_time", "uid"]).reset_index(drop=True); os.makedirs("rawout", exist_ok=True)
if os.environ.get("CHECK") == "1":
    q = pd.read_parquet(io.BytesIO(urllib.request.urlopen(B + f"bx_pot_credit/binned/competition={COMP}/date={DAY}/counts.parquet", timeout=300).read())); q = q[(q.asset.astype(str) == ASSET)]; q["start_time"] = q.start_time.astype("int64"); q = q[q.start_time.isin(o.start_time.unique())]; j = o.merge(q, on=["start_time", "hotkey"], suffixes=("", "_q"), how="outer", indicator=True); print("against the daily file:", j._merge.value_counts().to_dict(), "same sigma", bool(np.allclose(j.sigma[j._merge == "both"], j.sigma_q[j._merge == "both"]))); b = j[j._merge == "both"]; e = np.abs(b[cols].to_numpy(float) - b[[c + "_q" for c in cols]].to_numpy(float)); print("rows with any different count:", int((e.sum(1) > 0).sum()), "of", len(b), "largest difference", e.max()); print("only here:", j[j._merge == "left_only"][["uid", "fv", "n"]].drop_duplicates().head(8).to_dict("records"))
o.drop(columns="fv").to_parquet(f"rawout/{COMP}_{ASSET}.parquet", index=False); print("saved", len(o), f"{time.time() - t0:.0f}s")
