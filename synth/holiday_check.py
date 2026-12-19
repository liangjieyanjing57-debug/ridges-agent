"""Do Hyperliquid equity-type perps move like weekends on US market holidays? (public px1m closes)"""
import io, urllib.request
import numpy as np, pandas as pd, pyarrow.parquet as pq
d = pq.read_table(io.BytesIO(urllib.request.urlopen("https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/bx_pot_credit/px1m.parquet", timeout=300).read())).to_pandas()
ts = d["minute_ts"].astype("int64"); ts = ts // 1000 if ts.median() > 1e11 else ts
d["t"] = pd.to_datetime(ts, unit="s", utc=True)
out = {}
for a, g in d.groupby("asset"):
    g = g.sort_values("t")
    r = np.diff(np.log(g["close"].to_numpy(float)))
    t = g["t"].iloc[1:].reset_index(drop=True)
    day = t.dt.strftime("%Y-%m-%d")
    cat = np.where(t.dt.dayofweek >= 5, "weekend", "weekday")
    cat = np.where(day == "2026-11-26", "thanksgiving", cat)
    cat = np.where((day == "2026-11-27") & (t.dt.hour >= 18), "nov27_after18", cat)
    cat = np.where((day == "2026-11-27") & (t.dt.hour < 18), "nov27_before18", cat)
    s = pd.Series(r ** 2).groupby(cat).mean()
    out[a] = (s / s["weekday"]).round(3).to_dict()
print(pd.DataFrame(out).T.to_string())
