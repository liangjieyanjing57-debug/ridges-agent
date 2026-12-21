"""Which dates can be replayed? Earliest FINAL 24h_eq block, px1m coverage per equity-type asset, counts/prices for late November."""
import io, urllib.request, urllib.error
import pandas as pd, pyarrow.parquet as pq
B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"
def get(rel):
    try: return urllib.request.urlopen(B + rel, timeout=300).read()
    except urllib.error.HTTPError as e: return None
rpq = lambda rel: pq.read_table(io.BytesIO(get(rel))).to_pandas()
bl, meta = rpq("bx_pot_credit/blocks.parquet"), rpq("bx_pot_credit/blocks_meta.parquet")
for pot in ("24h_eq", "24h_crypto", "1h"):
    m = meta[(meta["pot"].astype(str) == pot)]
    print(pot, "meta blocks", len(m), "first", m["block_start"].min(), "last", m["block_start"].max(), "status", m["status"].astype(str).value_counts().to_dict())
px = rpq("bx_pot_credit/px1m.parquet")
mts = px["minute_ts"].astype("int64"); mts = mts // 1000 if mts.median() > 1e11 else mts
px["t"] = pd.to_datetime(mts, unit="s", utc=True)
print(px.groupby("asset")["t"].agg(["min", "max", "count"]).to_string())
for d in ("2026-11-14", "2026-11-21", "2026-11-26", "2026-11-28", "2026-12-01"):
    c = get(f"bx_pot_credit/binned/competition=24h/date={d}/counts.parquet")
    p = get(f"prices/date={d}/hour=12/prices.parquet")
    print(d, "counts", None if c is None else len(c), "prices", None if p is None else len(p))
