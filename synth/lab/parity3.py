"""The packaged code of version 3 on the public APIs, as the server will use it, against the study: same expected size? How long does
one forecast take? Also: do the 15-second blocks built step by step from the API equal the ones built from the public dumps?"""
import importlib, importlib.util, os, subprocess, sys, tempfile, time
import numpy as np, pandas as pd
os.environ["NF3_CACHE"] = tempfile.mkdtemp(); POT = os.environ["POT"]; REL = os.environ["REL"]; tl = 3600 if POT == "1h" else 86400
subprocess.run(f"mkdir -p pkg && curl -fsSL https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent/{REL}/nf3.tar.gz | tar xz -C pkg", shell=True, check=True)
sp = importlib.util.spec_from_file_location("nf3", "pkg/nf3/__init__.py", submodule_search_locations=["pkg/nf3"]); m = importlib.util.module_from_spec(sp); sys.modules["nf3"] = m; sp.loader.exec_module(m); N = importlib.import_module("nf3.live"); G, V3 = N.G, N.V3
g = pd.concat([pd.read_parquet(f"https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent/{b}/grid_{h}.parquet") for h in G.HS["1h" if POT == "1h" else POT] for b in [f"acc-{os.environ.get('PRE', 'final3')}-{POT.replace('_', '-')}-h{h}"]])
if POT == "24h_eq":                                     # first-stage size only: the thin-market corrections are checked separately
    class Z:
        def __init__(s, v): s.v = v
        def predict_row(s, x): return s.v
    G._H.update(meta=dict(assets=["AAPLX", "GOOGLX", "NVDAX", "SP500", "SPCX", "TSLAX", "WTIOIL", "XAU"]), p={h: Z(-30.0) for h in (5, 30, 180)}, s=Z(0.0))
else:
    end = int(pd.Timestamp("2026-12-20T10:00", tz="UTC").timestamp()); t0 = time.time(); a = N.sec_update("SOL", end - 3600); b = N.sec_update("SOL", end - 1800); b = N.sec_update("SOL", end); print(f"blocks from the API: {len(b)} in {time.time() - t0:.1f}s")
    raw = N._seconds("SOL", end - 7200, end); w = V3.blocks(*raw.T); j = b.merge(w, on="t"); j = j.iloc[1:]; print("built in steps against built at once, largest relative difference", {k: float(np.nanmax(np.abs(j[k + "_x"] - j[k + "_y"]) / (np.abs(j[k + "_y"]) + 1e-12))) for k in ("lc", "r1", "r5", "p5", "q", "n", "tb")}); N._sec.clear()
rng = np.random.default_rng(3); hi = min(int(g["T"].max()), int(time.time()) - 86400); lo = hi - (2 if POT == "24h_eq" else 4) * 86400; r, tm = [], []; A = sorted(g["asset"].unique()); q0 = g[(g["T"] >= lo) & (g["T"] <= hi)]; K = q0.set_index(["asset", "T", "h"])["ls"].to_dict()
Tb = np.sort(rng.choice(q0[q0["asset"] == A[0]]["T"].unique() // 3600 * 3600, 14 if POT == "24h_eq" else 8, replace=False)); off = {a: int(q0[q0["asset"] == a]["T"].iloc[0] % 300) for a in A}
for T0 in Tb:
    if POT != "24h_eq": N._mic.clear(); N.warm(int(T0))
    for a in A:
        T = int(T0) + off[a]; t0 = time.time(); p, sc = N.forecast(a, T, tl); tm.append((time.time() - t0, a, T0)); r += [(a, h, v[0] - K[(a, T, h)]) for h, v in sc.items() if (a, T, h) in K]
R = pd.DataFrame(r, columns=["asset", "h", "d"]); print(POT, "log size live minus study: mean / sd / largest"); print(R.groupby(["asset", "h"]).d.agg(["mean", "std", lambda x: x.abs().max()]).round(3).unstack().to_string()); s = np.array([q[0] for q in tm]); print(f"all: rows {len(R)} mean {R.d.mean():+.4f} sd {R.d.std():.4f}; seconds: first {s[0]:.1f}, median {np.median(s):.2f}, 90% {np.quantile(s, .9):.2f}")
T = int(time.time() // 60 * 60); s = []
if POT != "24h_eq": print("blocks", N.warm(T))
for a in A: t0 = time.time(); p, sc = N.forecast(a, T, tl); s.append(time.time() - t0); print("NOW", a, p.shape, "start", p[0, 0], {h: f"{100*np.exp(v[0]):.3f}%" for h, v in sc.items()}, G.shapes(POT, T, list(sc)))
T += 60; time.sleep(max(0, T - 43 - time.time())); t0 = time.time(); N._mic.clear()
for a in A: N.forecast(a, T, tl)
print(f"second time, all {len(A)}: {time.time() - t0:.1f}s; coins with second bars {sorted((N._mic.get('m') or {}))}"); print("done")
