"""Live code path (public APIs, as the server will use them) against the study: same scale? same closes? time per forecast?"""
import io, json, os, subprocess, sys, tempfile, time
import numpy as np, pandas as pd
os.environ["NF_CACHE"] = tempfile.mkdtemp(); sys.path[:0] = ["synth/nf", "synth/lab"]
import live as N, engine as G, clib as L
POT = os.environ["POT"]; root = "nfm/models"; os.makedirs(f"{root}/m_{POT}", exist_ok=True); tl = 3600 if POT == "1h" else 86400
subprocess.run(f"git fetch -q --depth 1 https://github.com/liangjieyanjing57-debug/ridges-agent lab2-{POT} && git archive FETCH_HEAD | tar x -C {root}/m_{POT}", shell=True, check=True)
g = pd.read_parquet(f"{root}/m_{POT}/grid.parquet"); px = pd.read_parquet(f"{root}/m_{POT}/px1m.parquet")
if POT == "24h_eq":                                     # base scale only: the thin-asset corrections were checked separately
    class Z:
        def __init__(s, v): s.v = v
        def predict_row(s, x): return s.v
    G._H.update(meta=dict(assets=["AAPLX", "GOOGLX", "NVDAX", "SP500", "SPCX", "TSLAX", "WTIOIL", "XAU"]), p={h: Z(-30.0) for h in (5, 30, 180)}, s=Z(0.0))
    now = int(time.time() // 60 * 60 - 120)
    for a in N.HLC:
        d = N._hl(a, now - 4900 * 60, now).drop_duplicates("t").set_index("t")["close"]; q = px[px["asset"] == a].drop_duplicates("t").set_index("t")["close"].astype(float); j = d.index.intersection(q.index); x, y = d.loc[j], q.loc[j]
        print(f"closes {a}: common minutes {len(j)}, equal {(np.abs(x / y - 1) < 1e-9).mean():.4f}, median gap when different {np.median(np.abs(x / y - 1)[np.abs(x / y - 1) >= 1e-9]) * 1e4 if (np.abs(x / y - 1) >= 1e-9).any() else 0:.3f} bp; minutes missing in the API {len(set(range(int(d.index[0]), int(d.index[-1]) + 60, 60)) - set(d.index))}, in the scorer's file {len(set(range(int(q.index[0]), int(q.index[-1]) + 60, 60)) - set(q.index))}")
rng = np.random.default_rng(3); hi = min(int(g["T"].max()), int(time.time()) - 86400); lo = hi - (2 if POT == "24h_eq" else 5) * 86400; r, tm = [], []
for a in sorted(g["asset"].unique()):
    q = g[(g["asset"] == a) & (g["T"] >= lo) & (g["T"] <= hi)]; Ts = np.sort(rng.choice(q["T"].unique(), 12, replace=False)); k = q.set_index(["T", "h"])["ls"].to_dict()
    for T in Ts:
        t0 = time.time(); p, sc = N.forecast(a, int(T), tl, root); tm.append(time.time() - t0); r += [(a, h, v[0] - k[(T, h)]) for h, v in sc.items()]
R = pd.DataFrame(r, columns=["asset", "h", "d"]); print(POT, "log scale live minus study: mean / sd / largest"); print(R.groupby(["asset", "h"]).d.agg(["mean", "std", lambda x: x.abs().max()]).round(3).unstack().to_string()); print(f"all: mean {R.d.mean():+.4f} sd {R.d.std():.4f}; seconds first {tm[0]:.1f}, median {np.median(tm):.2f}, max after first {np.max(tm[1:]):.2f}")
T = int(time.time() // 60 * 60 + 120)
for a in sorted(g["asset"].unique()): p, sc = N.forecast(a, T, tl, root); print("NOW", a, p.shape, "start", p[0, 0], {h: f"{100*np.exp(v[0]):.3f}%" for h, v in sc.items()}, "distinct end prices", len(np.unique(p[:, -1])))
print("done")
