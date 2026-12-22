"""Inputs of version 3 for the scorer's rounds since 2026-11-24 (no training): one file per pot and horizon, for local tests."""
import os
src = open("synth/lab/final3.py").read(); a = src.index("import torch, torch.nn as nn"); b = src.index("h = int(os.environ[\"ACC_H\"])"); c = src.index("def net(Z, yy, w, seed"); d = src.index("# ---- predictions since 2026-11-24")
code = src[:a] + 'os.makedirs("pub", exist_ok=True)\n' + src[b:c]
exec(compile(code, "final3-part", "exec"), globals())
tail = src[d:]; e = tail.index("    out.append("); exec(compile(tail[:e].replace('T = np.arange(ts("2026-11-24"), b.t0 + 60 * (b.n - 1), 300) + off(a)', 'T = np.arange(ts("2026-11-24"), b.t0 + 60 * (b.n - 1), STP) + off(a)').replace("px = rq(", "STP = 900 if POT == '1h' else (1800 if not EQ else 1800); px = rq(") + "    keep = list(dict.fromkeys(fe + ['_base', '_ret', '_T', '_rvT'])); x = x.reindex(columns=list(dict.fromkeys(list(x.columns) + keep))); out.append(x[keep].astype('float32').assign(asset=a, T=T, h=h, ret=x['_ret'].to_numpy(float), base=x['_base'].to_numpy(float)))\n", "tail", "exec"), globals())
o = pd.concat(out, ignore_index=True); o.to_parquet(f"pub/x_{h}.parquet", index=False, compression="zstd"); print("done", o.shape, f"{time.time()-t0:.0f}s")
