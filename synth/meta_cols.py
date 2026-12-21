"""Which scoring settings are published per block (blocks_meta), and what the latest pot-credit JSON carries at top level."""
import io, json, urllib.request
import pandas as pd, pyarrow.parquet as pq
B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"
m = pq.read_table(io.BytesIO(urllib.request.urlopen(B + "bx_pot_credit/blocks_meta.parquet", timeout=120).read())).to_pandas()
print("columns", list(m.columns))
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 60); pd.set_option("display.max_colwidth", 60)
for pot, g in m.groupby(m["pot"].astype(str)):
    g = g.sort_values("block_start")
    print("\n", pot, len(g)); print(g.tail(3).T.to_string())
    for c in g.columns:
        u = g[c].astype(str).unique()
        if 1 < len(u) <= 6:
            print("  varies:", c, list(u)[:6])
pc = json.load(urllib.request.urlopen(B + "latest/bx_pot_credit.json", timeout=60))
print("\nlatest/bx_pot_credit.json top:", {k: (v if not isinstance(v, (list, dict)) else type(v).__name__) for k, v in pc.items()})
