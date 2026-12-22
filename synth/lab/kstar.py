"""Compact public data set for studying which forecasts add something to the crowd: for every scored row (asset, T, h) the
smoothed probability every published key gave to the bin that came true, the same for the key's forecast one day earlier,
the realised z and the published sigma, and each key's forecast mean / sd in z."""
import io, os, sys
import numpy as np, pandas as pd, pyarrow.parquet as pq
sys.path.insert(0, "synth/lab"); import clib as L
POT = os.environ["POT"]; HS = [5, 15, 30, 60] if POT == "1h" else [5, 30, 180, 1440]; comp = "1h" if POT == "1h" else "24h"
A24 = ["BTC", "ETH", "SOL", "XRP", "HYPE", "XAU", "SP500", "NVDAX", "GOOGLX", "TSLAX", "AAPLX", "WTIOIL", "SPCX"]; AS = A24[5:] if POT == "24h_eq" else A24[:5]
sec = lambda x: np.where(x.astype("int64") > 1e11, x.astype("int64") // 1000, x.astype("int64")); rq = lambda rel: (lambda r: None if r is None else pq.read_table(io.BytesIO(r)).to_pandas())(L.fetch(L.B + rel))
CEN = np.concatenate([[-6.3], (L.EDGES[:-1] + L.EDGES[1:]) / 2, [6.3]]); prev = {}; R, P, Q, MU, SD = [], [], [], [], []
for dd in pd.date_range("2026-11-30", "2026-12-21"):
    c = rq(f"bx_pot_credit/binned/competition={comp}/date={dd:%Y-%m-%d}/counts.parquet")
    if c is None: print("no counts", dd.date()); continue
    c = c[c["asset"].isin(AS)].copy(); c["T"] = sec(c["start_time"]); c = c[c["T"] % 900 == 0] if comp == "1h" else c[(c["T"] % 3600) // 60 == c["asset"].map({a: A24.index(a) % 5 for a in AS})]; fr = []
    for k in range(27 if comp == "1h" else 51):
        u = dd + pd.Timedelta(hours=k); q = rq(f"prices/date={u:%Y-%m-%d}/hour={u:%H}/prices.parquet")
        if q is not None: fr.append(q[q["asset"].isin(AS)][["asset", "grid_ts", "price"]])
    q = pd.concat(fr); q["G"] = sec(q["grid_ts"]); q = q.drop_duplicates(["asset", "G"]).set_index(["asset", "G"])["price"].astype(float).to_dict(); cur = {}
    cols = [[f"h{h}_b{b:02d}" for b in range(32)] for h in HS]
    for (a, T), g in c.groupby(["asset", "T"]):
        uid = g["uid"].to_numpy(int); C = np.stack([g[x].to_numpy("uint16") for x in cols], 1); cur[(a, T)] = (uid, C); s1 = float(g["sigma"].iloc[0]); p0 = q.get((a, T)); old = prev.get((a, T - 86400))
        for j, h in enumerate(HS):
            p1 = q.get((a, T + 60 * h))
            if p0 is None or p1 is None: continue
            z = np.log(p1 / p0) / (s1 * np.sqrt(h / 60)); k = int(np.searchsorted(L.EDGES, z, side="right")); n = C[:, j].sum(1).astype(float); pr = C[:, j] / n[:, None]
            v = np.full(256, np.nan, "float32"); v[uid] = (C[:, j, k] + .5) / (n + 16); w = np.full(256, np.nan, "float32"); m = np.full(256, np.nan, "float32"); s = m.copy(); m[uid] = pr @ CEN; s[uid] = np.sqrt(np.maximum(pr @ CEN ** 2 - (pr @ CEN) ** 2, 0))
            if old is not None: w[old[0]] = (old[1][:, j, k] + .5) / (old[1][:, j].sum(1) + 16)
            R.append((a, T, h, z, k, s1)); P.append(v); Q.append(w); MU.append(m); SD.append(s)
    prev = cur; print(dd.date(), len(R), flush=True)
d = f"labdata/m_{POT}"; os.makedirs(d, exist_ok=True); pd.DataFrame(R, columns=["asset", "T", "h", "z", "k", "sigma"]).to_parquet(f"{d}/rows.parquet", index=False)
np.savez_compressed(f"{d}/p.npz", P=np.array(P, "float16").astype("float32") if False else np.array(P, "float32"), Q=np.array(Q, "float32")); np.savez_compressed(f"{d}/shape.npz", MU=np.array(MU, "float16"), SD=np.array(SD, "float16"))
bl = rq("bx_pot_credit/blocks.parquet"); bl[bl["pot"].astype(str) == POT].to_parquet(f"{d}/blocks.parquet", index=False); mt = rq("bx_pot_credit/blocks_meta.parquet"); mt[mt["pot"].astype(str) == POT].astype(str).to_parquet(f"{d}/meta.parquet", index=False); print("done")
