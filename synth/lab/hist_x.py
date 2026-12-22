"""Compact inputs of version 3 for the whole history (public prices only): chosen columns as int16 (x 200, missing = -32768), one file per
pot and horizon, for local tests of slow adaptation to the current regime."""
import os
src = open("synth/lab/final3.py").read(); a = src.index("import torch, torch.nn as nn"); b = src.index("h = int(os.environ[\"ACC_H\"])"); c = src.index("def net(Z, yy, w, seed")
exec(compile(src[:a] + 'os.makedirs("pub", exist_ok=True)\n' + src[b:c], "final3-part", "exec"), globals())
SH = ["sT_d5", "sT_d20", "sT_w4", "sT_w8", "sT_1d", "se_w26_ny", "se_w52_ny", "se_w26_utc", "se_w52_utc", "se_o26_ny"]
CM = ["_base", "rv2", "rv5", "rv10", "rv15", "rv30", "rv60", "rv120", "rv240", "rv480", "rv2880", "rv10080", "rv40320", "pk5", "pk15", "pk60", "pk240", "jmp60", "jmp240", "jmp1440", "sR15_d20", "sR60_d20", "sR240_d20",
      "tr5", "tr15", "tr60", "tr240", "vo5", "vo15", "vo60", "vo240", "aret5", "aret15", "aret60", "aret240", "aret1440", "ret60", "ret240", "ret1440", "imb60", "m_p5_4", "m_p5_20", "m_r1_4", "m_ns1", "m_ns5d", "m_n_4", "m_n_20", "m_n_60", "m_q_60",
      "m_im_20", "m_ar_4", "m_ar_20", "m_ar_60", "mk_mean_4", "mk_mean_20", "mk_mean_60", "mk_max_60", "iv_BTC", "iv_BTC_ch", "iv_ETH", "iv_ETH_ch"]
if EQ: SH = list(fe)
keep = [q for q in SH + (CM if os.environ.get("COMMON") == "1" else []) if q in X.columns]; q = g & (t >= ts("2022-12-01")); o = pd.DataFrame({"i": ii[q].astype("int8"), "T": t[q].astype("int64")})
for k in keep: v = X.loc[q, k].to_numpy(float) * 200; o[k] = np.where(np.isfinite(v), np.clip(np.round(v), -32767, 32767), -32768).astype("int16")
o.to_parquet(f"pub/hx_{h}.parquet", index=False, compression="zstd"); print("done", o.shape, os.path.getsize(f"pub/hx_{h}.parquet") // 1000000, "MB", f"{time.time()-t0:.0f}s")
