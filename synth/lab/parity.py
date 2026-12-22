"""Does the live code path reproduce the tested December forecasts? Fetches data the way the server will (public APIs), builds
the forecast as of T - 3 min, bins the 1000 paths with the published sigma and compares with the tested counts."""
import io, os, subprocess, sys, tarfile, time, tempfile
import numpy as np, pandas as pd, pyarrow.parquet as pq
os.environ["NF_CACHE"] = tempfile.mkdtemp(); sys.path[:0] = ["synth/nf", "synth/lab"]
import live as N, engine as G, clib as L
POT = os.environ["POT"]; root = "nfm/models"; os.makedirs(f"{root}/m_{POT}", exist_ok=True)
subprocess.run(f"git fetch -q --depth 1 https://github.com/liangjieyanjing57-debug/ridges-agent lab-{POT} && git archive FETCH_HEAD | tar x -C {root}/m_{POT}", shell=True, check=True)
D = pd.read_parquet(f"{root}/m_{POT}/december.parquet"); comp = "1h" if POT == "1h" else "24h"; sec = lambda x: np.where(x.astype("int64") > 1e11, x.astype("int64") // 1000, x.astype("int64"))
c = pq.read_table(io.BytesIO(L.fetch(L.B + f"bx_pot_credit/binned/competition={comp}/date=2026-12-20/counts.parquet"))).to_pandas(); c["T"] = sec(c["start_time"]); sg = c.groupby(["asset", "T"])["sigma"].first().to_dict(); tl, ti = (3600, 60) if comp == "1h" else (86400, 300)
day0 = int(pd.Timestamp("2026-12-20", tz="UTC").timestamp()); D = D[D["T"] >= day0]; Ts = sorted(D["T"].unique()); pick = D[D["T"].isin([t for i, t in enumerate(Ts) if i % (len(Ts) // 8) == 0 or i < 6])].sort_values(["T", "asset"])
err, tm = [], []
for a, T, cb in pick.itertuples(index=False):
    if (a, T) not in sg: continue
    t0 = time.time(); px, sc = N.forecast(a, int(T), tl, root); tm.append(time.time() - t0); tst = np.frombuffer(cb, "uint16").reshape(4, 32); lr = np.log(px / px[:, [0]])
    for j, h in enumerate(G.HS[POT]):
        s = sg[(a, T)] * np.sqrt(h / 60); z = lr[:, h * 60 // ti] / s; k = np.bincount(np.searchsorted(L.EDGES, z, side="right"), minlength=32); sd = lambda q: np.sqrt((q * np.concatenate([[-6.2], (L.EDGES[:-1] + L.EDGES[1:]) / 2, [6.2]]) ** 2).sum() / q.sum())
        err.append((a, T, h, np.abs(k - tst[j]).sum() / 2000, sd(k) / sd(tst[j])))
E_ = pd.DataFrame(err, columns=["a", "T", "h", "tv", "ratio"]); print(f"{POT}: {len(E_)} rows; mass moved between bins mean {E_.tv.mean():.4f} max {E_.tv.max():.4f}; width ratio live/tested mean {E_.ratio.mean():.4f} min {E_.ratio.min():.3f} max {E_.ratio.max():.3f}")
print(E_.groupby(["a", "h"])[["tv", "ratio"]].mean().unstack().round(3).to_string()); print(f"seconds per forecast: first {tm[0]:.1f}, then median {np.median(tm[len(tm)//2:]):.2f} max {np.max(tm[len(tm)//2:]):.2f}")
# right now, as the service would
now = int(time.time()); T = (now // 900 + 1) * 900 if comp == "1h" else (now // 3600 + 1) * 3600
for a in sorted(set(D["asset"])):
    t0 = time.time(); T_ = min(T, now // 60 * 60 + 120); px, sc = N.forecast(a, T_, tl, root); print("NOW", a, pd.Timestamp(T_, unit="s"), "p0 %.4f" % px[0, 0], {h: f"{100*np.exp(v[0]):.3f}%" for h, v in sc.items()}, f"{time.time()-t0:.1f}s")
print("done")
