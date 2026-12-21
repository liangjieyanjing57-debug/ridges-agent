"""Is a key's block credit persistent (consistent with a weight learned from its recent past)?
For each pot: rank correlation between a key's credit in block k and in block k+1, k+2, k+4; and the share of
top-5 keys in a block that are again in the top 10 in the next block."""
import io, urllib.request
import numpy as np, pandas as pd, pyarrow.parquet as pq
B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"
rpq = lambda r: pq.read_table(io.BytesIO(urllib.request.urlopen(B + r, timeout=300).read())).to_pandas()
bl, meta = rpq("bx_pot_credit/blocks.parquet"), rpq("bx_pot_credit/blocks_meta.parquet")
final = meta[meta["status"].astype(str).str.upper().str.startswith("FINAL")][["pot", "block_start"]]
bl = bl.merge(final, on=["pot", "block_start"])
for pot, g in bl.groupby(bl["pot"].astype(str)):
    W = g.pivot_table(index="block_start", columns="uid", values="credit").sort_index()
    out = {}
    for lag in (1, 2, 4, 6):
        rs = []
        for i in range(len(W) - lag):
            a, b = W.iloc[i], W.iloc[i + lag]
            j = pd.concat([a, b], axis=1).dropna()
            if len(j) > 20:
                rs.append(j.corr(method="spearman").iloc[0, 1])
        out[f"lag{lag}"] = round(float(np.mean(rs)), 3)
    keep = []
    for i in range(len(W) - 1):
        top5 = W.iloc[i].dropna().nlargest(5).index
        top10n = W.iloc[i + 1].dropna().nlargest(10).index
        keep.append(len(set(top5) & set(top10n)) / 5)
    big = []
    for i in range(len(W) - 1):
        a = W.iloc[i].dropna(); nb = W.iloc[i + 1]
        hi = a[a >= a.quantile(0.95)].index; lo = a[a <= a.quantile(0.5)].index
        big.append((nb.reindex(hi).abs().median(), nb.reindex(lo).abs().median()))
    big = np.array(big)
    print(pot, "blocks", len(W), "keys", W.shape[1], "rank corr by lag", out,
          "| top5 again in next top10 %.2f" % np.mean(keep),
          "| next-block |credit| median: after top-5%% %.3f vs after bottom half %.3f" % tuple(np.nanmean(big, 0)))
