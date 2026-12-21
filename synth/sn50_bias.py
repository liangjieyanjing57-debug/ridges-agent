"""Our live SN50 forecasts (uid 18): mean forecast z (drift) and width vs field, by asset, day and horizon.
Also the realised mean z (did the market drift?) and the same numbers for the top keys as a reference."""
import io, os, time, urllib.request
from datetime import datetime, timezone
import numpy as np, pandas as pd, pyarrow.parquet as pq
B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"
DAYS = os.environ.get("DAYS", "2026-12-17,2026-12-18,2026-12-19").split(",")
KEYS = [18, 211, 118, 66, 165, 23, 113]
EDGES = np.arange(-6.0, 6.0001, 0.4); CEN = np.concatenate([[-6.2], (EDGES[:-1] + EDGES[1:]) / 2, [6.2]])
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
for COMP in ("24h", "1h"):
    H = [5, 15, 30, 60] if COMP == "1h" else [5, 30, 180, 1440]
    cnt = pd.concat([rpq(f"bx_pot_credit/binned/competition={COMP}/date={d}/counts.parquet") for d in DAYS], ignore_index=True)
    cnt["T"] = unix(cnt["start_time"]); cnt["day"] = pd.to_datetime(cnt["T"], unit="s", utc=True).dt.strftime("%m-%d")
    cols = [[f"h{h}_b{b:02d}" for b in range(32)] for h in H]
    PR = np.stack([(cnt[c].to_numpy(float) + 0.5) / (cnt["n"].to_numpy(float)[:, None] + 16.0) for c in cols], axis=1)
    mu = PR @ CEN; sd = np.sqrt(np.maximum(PR @ CEN ** 2 - mu ** 2, 1e-9))
    for i, h in enumerate(H):
        cnt[f"mu{h}"] = mu[:, i]; cnt[f"sd{h}"] = sd[:, i]
    hl = H[-1]
    fmed = cnt.groupby(["asset", "T"])[[f"mu{hl}", f"sd{hl}"]].median().rename(columns={f"mu{hl}": "f_mu", f"sd{hl}": "f_sd"})
    c = cnt.join(fmed, on=["asset", "T"])
    c["sd_rel"] = c[f"sd{hl}"] / c["f_sd"]
    print(f"\n######## {COMP}: horizon {hl} min. mean forecast z (mu) and width vs field median, by asset")
    t = c[c["uid"].isin(KEYS)].pivot_table(index="uid", columns="asset", values=f"mu{hl}", aggfunc="mean")
    t.loc["field_median"] = c.groupby("asset")["f_mu"].mean()
    print("mu:\n" + t.round(3).to_string())
    t = c[c["uid"].isin(KEYS)].pivot_table(index="uid", columns="asset", values="sd_rel", aggfunc="mean")
    print("width vs field:\n" + t.round(3).to_string())
    o = c[c["uid"] == 18]
    print("ours by day: mu (all assets) per horizon")
    print(o.groupby("day")[[f"mu{h}" for h in H]].mean().round(3).to_string())
    print("ours by day: width vs field")
    print(o.groupby("day")["sd_rel"].mean().round(3).to_string())
print("done")
