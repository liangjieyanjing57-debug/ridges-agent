"""Our UID's BX standing per pot and block (provisional and matured) from the public bucket."""
import io, urllib.request
import pandas as pd, pyarrow.parquet as pq
B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/bx_pot_credit/"
UID = 18
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 30)
rd = lambda n: pq.read_table(io.BytesIO(urllib.request.urlopen(B + n, timeout=180).read())).to_pandas()
bl, meta, cur = rd("blocks.parquet"), rd("blocks_meta.parquet"), rd("current.parquet")
print("blocks cols", list(bl.columns)); print("meta cols", list(meta.columns))
bcol = "block_start" if "block_start" in bl.columns else [c for c in bl.columns if "block" in c][0]
ccol = "credit" if "credit" in bl.columns else [c for c in bl.columns if "credit" in c][0]
mb = "block_start" if "block_start" in meta.columns else [c for c in meta.columns if "block" in c][0]
for pot, g in bl.groupby("pot"):
    for b in sorted(g[bcol].unique())[-5:]:
        gb = g[g[bcol] == b].sort_values(ccol, ascending=False).reset_index(drop=True)
        m = meta[(meta["pot"] == pot) & (meta[mb] == b)]
        st = m["status"].iloc[0] if "status" in m.columns and len(m) else "?"
        ours = gb.index[gb["uid"] == UID].tolist()
        oc = float(gb.loc[ours[0], ccol]) if ours else None
        print(f"{pot:11s} {str(b)[:16]} {st:12s} n={len(gb):3d} pos={int((gb[ccol] > 0).sum()):3d} p90={gb[ccol].quantile(0.9):+.3f} "
              f"max={gb[ccol].max():+.3f} ours={oc if oc is None else round(oc, 4)} rank={ours[0] + 1 if ours else '-'}")
print("\ncurrent (our rows):")
print(cur[cur["uid"] == UID].to_string())
