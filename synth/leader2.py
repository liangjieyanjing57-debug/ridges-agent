"""Per-pot view of the leaders (#1 UID 118 etc.) vs ours, and their recent block credits."""
import io, urllib.request
import pandas as pd, pyarrow.parquet as pq
B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/bx_pot_credit/"
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 40)
rd = lambda n: pq.read_table(io.BytesIO(urllib.request.urlopen(B + n, timeout=180).read())).to_pandas()
cur, bl = rd("current.parquet"), rd("blocks.parquet")
U = [118, 114, 181, 165, 94, 18]
c = cur[cur.uid.isin(U)][["uid", "pot", "reg_block", "credit_trailing", "debt", "ramp", "pot_weight", "contribution", "ledger_start_utc"]]
print(c.sort_values(["uid", "pot"]).to_string())
print("\nblocks cols", list(bl.columns), bl.dtypes.to_dict())
bcol = [x for x in bl.columns if "block" in x and "start" in x]
bcol = bcol[0] if bcol else [x for x in bl.columns if "block" in x][0]
ccol = "credit" if "credit" in bl.columns else [x for x in bl.columns if "credit" in x][0]
print("using", bcol, ccol, "sample", bl[bcol].iloc[:3].tolist())
for pot, g in bl.groupby("pot"):
    piv = g[g.uid.isin(U)].pivot_table(index=bcol, columns="uid", values=ccol, aggfunc="sum").sort_index().tail(14)
    print(f"\n== {pot}: last 14 blocks, credit by uid")
    print(piv.round(3).to_string())
