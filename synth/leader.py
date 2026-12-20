"""SN50 leaderboard: who is #1 and by how much. current.parquet + credit sums per pot over recent days."""
import io, urllib.request
import pandas as pd, pyarrow.parquet as pq
B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/bx_pot_credit/"
UID = 18
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 40)
rd = lambda n: pq.read_table(io.BytesIO(urllib.request.urlopen(B + n, timeout=180).read())).to_pandas()
cur, bl = rd("current.parquet"), rd("blocks.parquet")
print("current cols", list(cur.columns), "rows", len(cur))
num = [c for c in cur.columns if pd.api.types.is_numeric_dtype(cur[c]) and c != "uid"]
key = next((c for c in ("weight", "w", "share", "payout_share", "total_weight") if c in cur.columns), None)
if key is None:
    key = next((c for c in num if "weight" in c or "share" in c), num[-1] if num else None)
print("sort key", key)
if key:
    agg = cur.groupby("uid")[num].sum() if cur["uid"].duplicated().any() else cur.set_index("uid")[num]
    agg = agg.sort_values(key, ascending=False)
    agg["rank"] = range(1, len(agg) + 1)
    print(agg.head(15).to_string())
    print("ours:\n", agg.loc[[UID]].to_string() if UID in agg.index else "not in current")
bcol = "block_start" if "block_start" in bl.columns else [c for c in bl.columns if "block" in c][0]
ccol = "credit" if "credit" in bl.columns else [c for c in bl.columns if "credit" in c][0]
bl["bs"] = pd.to_datetime(bl[bcol].astype(str), utc=True, errors="coerce")
last = bl["bs"].max()
for days in (3, 7):
    w = bl[bl["bs"] > last - pd.Timedelta(days=days)]
    print(f"\n== credit sum per pot, last {days} days (blocks up to {last})")
    for pot, g in w.groupby("pot"):
        s = g.groupby("uid")[ccol].sum().sort_values(ascending=False)
        r = {u: i + 1 for i, u in enumerate(s.index)}
        print(f"{pot:11s} n={len(s):3d} top5 " + " ".join(f"uid{u}:{v:+.2f}" for u, v in s.head(5).items())
              + f" | ours {s.get(UID, float('nan')):+.3f} rank {r.get(UID, '-')}")
