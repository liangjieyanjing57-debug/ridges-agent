"""One-off: SN50 BX standing of our UID 18 from the validator's public S3 bucket (provisional + matured blocks)."""
import io, json, subprocess, sys, urllib.request
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "pyarrow", "pandas"], check=False)
import pandas as pd, pyarrow.parquet as pq
B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/bx_pot_credit/"
UID, HK = 18, "5DAATGdHfs3XdtiYgU15wjHnV3nBReuNn8mYGKyNJV8ELXLC"
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 40); pd.set_option("display.max_colwidth", 30)
def rd(n):
    return pq.read_table(io.BytesIO(urllib.request.urlopen(B + n, timeout=120).read())).to_pandas()
for name in ("blocks_meta.parquet", "blocks.parquet", "current.parquet"):
    try:
        d = rd(name)
    except Exception as e:
        print("ERR", name, repr(e)[:200]); continue
    print(f"===== {name} rows={len(d)} cols={list(d.columns)}")
    if name == "blocks_meta.parquet":
        sc = [c for c in d.columns if c in ("pot", "block_start", "block_start_utc", "status", "matured", "n_players", "n_fit_rows", "n_eval_rows", "computed_at_utc")]
        print(d.sort_values(d.columns[1] if "block_start" not in d.columns else "block_start").tail(12)[sc or d.columns[:10]].to_string())
    if name == "blocks.parquet":
        bcol = "block_start" if "block_start" in d.columns else [c for c in d.columns if "block" in c][0]
        ucol = "uid" if "uid" in d.columns else None
        mine = d[(d.get("uid") == UID) | (d.get("hotkey", pd.Series(dtype=str)) == HK)] if ucol else d.iloc[0:0]
        print("OUR ROWS:\n", mine.to_string()[:4000])
        ccol = "credit" if "credit" in d.columns else [c for c in d.columns if "credit" in c][0]
        for pot, g in d.groupby("pot"):
            last = g[bcol].max()
            gl = g[g[bcol] == last].sort_values(ccol, ascending=False)
            pos = gl[ccol].clip(lower=0)
            print(f"--- pot {pot} latest block {last}: rows {len(gl)}, positive {int((gl[ccol] > 0).sum())}, sum+ {pos.sum():.3f}, "
                  f"top10 {[round(x, 3) for x in gl[ccol].head(10)]}, ours {gl.loc[gl['uid'] == UID, ccol].tolist() if 'uid' in gl else '?'}")
            prev = sorted(g[bcol].unique())[-4:]
            for b in prev:
                gb = g[g[bcol] == b]
                print(f"    block {b}: n {len(gb)} pos {int((gb[ccol] > 0).sum())} p90 {gb[ccol].quantile(0.9):.3f} max {gb[ccol].max():.3f} ours {gb.loc[gb['uid'] == UID, ccol].tolist() if 'uid' in gb else '?'}")
    if name == "current.parquet":
        print("OUR ROWS:\n", d[d["uid"] == UID].to_string()[:3000])
        if "final_weight" in d.columns:
            w = d.groupby("uid")["final_weight"].sum().sort_values(ascending=False)
            print("final_weight top20:", [(int(u), round(float(x), 4)) for u, x in w.head(20).items()])
            print("n>=2.48%:", int((w >= 0.0248).sum()), " n>=1%:", int((w >= 0.01).sum()), " n>0.1%:", int((w > 0.001).sum()))
