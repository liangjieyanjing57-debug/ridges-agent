"""Walk-forward comparison on the saved cells: plain mean, weights by lead, bias removed with earlier start times only."""
import glob, sys, datetime as dt, numpy as np, json, os
fs = sorted(glob.glob(sys.argv[1] + "/**/cells_*.npz", recursive=True)); print(len(fs), "start times")
D = {dt.datetime.strptime(f[-14:-4], "%Y%m%d%H"): np.load(f) for f in fs}; RS = sorted(D)
TEST = [r for r in RS if r >= dt.datetime(2026, 11, 8)]; LAG = 6; H = np.arange(61) * 6
def score(e, w, k0): e = e[k0:]; return 0.5 * (((e ** 2) @ w).mean() ** .5 + (np.abs(e) @ w).mean())
os.makedirs("out", exist_ok=True); summ = {}
for v in "tuvs":
    k0 = 1 if v == "s" else 0; w = D[RS[0]][v + "_w"]; X = {}
    for r in RS: X[r] = {n: (D[r][f"{v}_{n}"].astype(np.float32) if f"{v}_{n}" in D[r].files else None) for n in "TAIP"}
    rel = {}
    for r in TEST:
        if X[r]["P"] is None: continue
        T = X[r]["T"]; p = score(X[r]["P"] - T, w, k0); c = {}
        A, I = X[r]["A"], X[r]["I"]; c["A"] = A; c["I"] = I; c["mean"] = 0.5 * (A + I)
        out = {n: np.zeros_like(T) for n in ("bias", "bias+w", "bias+w+slope")}
        for k in range(k0, 61):
            tr = [q for q in RS if q < r and q + dt.timedelta(hours=int(H[k]) + 24 * LAG) <= r]
            nb = [j for j in range(max(k0, k - 8), min(61, k + 9)) if (j - k) % 4 == 0]            # same hour of day, up to 2 days around
            tr2 = [(q, j) for q in tr for j in nb if q + dt.timedelta(hours=int(H[j]) + 24 * LAG) <= r]
            if not tr2: 
                for n in out: out[n][k] = 0.5 * (A[k] + I[k])
                continue
            eA = np.stack([X[q]["A"][j] - X[q]["T"][j] for q, j in tr2]); eI = np.stack([X[q]["I"][j] - X[q]["T"][j] for q, j in tr2])
            n = len({q for q, j in tr2}); vA = eA.var(0) / max(n, 1); vI = eI.var(0) / max(n, 1); mA = eA.mean(0); mI = eI.mean(0)
            sA = np.maximum(mA ** 2 - vA, 0) / np.maximum(mA ** 2, 1e-9); sI = np.maximum(mI ** 2 - vI, 0) / np.maximum(mI ** 2, 1e-9)
            a = A[k] - sA * mA; i = I[k] - sI * mI
            out["bias"][k] = 0.5 * (a + i)
            dA = eA - sA * mA; dI = eI - sI * mI
            ww = np.tile(w, (len(dA), 1)); saa = (ww * dA * dA).sum(); sii = (ww * dI * dI).sum(); sai = (ww * dA * dI).sum()
            q = np.clip((sii - sai) / max(saa + sii - 2 * sai, 1e-9), 0, 1); q = (q * n + 0.5 * 2) / (n + 2)
            m = q * a + (1 - q) * i; out["bias+w"][k] = m
            c0 = np.stack([X[z]["T"][j] for z, j in tr2]).mean(0)
            f = np.stack([q * (X[z]["A"][j] - sA * mA) + (1 - q) * (X[z]["I"][j] - sI * mI) for z, j in tr2]) - c0; t = np.stack([X[z]["T"][j] for z, j in tr2]) - c0
            b = (ww * f * t).sum() / max((ww * f * f).sum(), 1e-9); b = np.clip((b * n + 4) / (n + 4), 0.3, 1.1)
            out["bias+w+slope"][k] = c0 + b * (m - c0)
        c.update(out); rel[r] = {n: score(x - T, w, k0) / p - 1 for n, x in c.items()}
        half = 0.5 * (c["bias+w"] + X[r]["P"]); rel[r]["with pub"] = score(half - T, w, k0) / p - 1
        e = {n: x - T for n, x in c.items()}; e["pub"] = X[r]["P"] - T
        for n in ("pub", "mean", "bias+w", "bias+w+slope"): summ.setdefault(v, {}).setdefault(n, []).append([float(((e[n][a:b] ** 2) @ w).mean()) for a, b in ((k0, 8), (8, 20), (20, 40), (40, 61))])
        print(v, f"{r:%m-%d %H}", str(D[r][v + "_who"]), "pub %.3f" % p, {n: "%+.1f%%" % (100 * x) for n, x in rel[r].items()}, flush=True)
    N = list(next(iter(rel.values())).keys())
    print("==", v, "tests", len(rel), {n: "%+.1f%% wins %d" % (100 * np.mean([x[n] for x in rel.values()]), sum(x[n] < 0 for x in rel.values())) for n in N})
    for n, a in summ[v].items(): print("    rmse days 0-2, 2-5, 5-10, 10-15", n, [round(float(np.sqrt(x)), 3) for x in np.mean(a, 0)])
    json.dump({f"{r:%Y%m%d%H}": {k: float(x) for k, x in y.items()} for r, y in rel.items()}, open(f"out/w5_{v}.json", "w"))
