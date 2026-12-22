"""Rehearsal of the server install (package v2): official miner repo + our files, all 18 forecasts through the real service code,
the official format check, timing, tick grid, unchanged prices, and the fallback when the new model is broken."""
import os, subprocess, sys, time
REL = "https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent/73cada36a30c67f34c34d9bc614e97105ff75f56/nf2.tar.gz"; SHA = "dd01b2138d55648c2bc9d06b9986e5cfbc2db892323ffe0adcf36ab70f32776e"
sh = lambda c: subprocess.run(c, shell=True, check=True)
if len(sys.argv) == 1:
    H = os.path.abspath("e2e"); os.makedirs(H, exist_ok=True)
    sh(f"cd {H} && git clone -q --depth 1 https://github.com/synthdataco/synth-subnet.git && curl -fsSL {REL} -o nf2.tar.gz && echo '{SHA}  nf2.tar.gz' | sha256sum -c - && mkdir x && tar xzf nf2.tar.gz -C x")
    M = f"{H}/synth-subnet/synth/miner"; sh(f"cp -r {H}/x/nf {H}/x/live_sim.py {M}/ && cp {H}/x/push_miner.py {H}/synth-subnet/ && cp synth/modeling.py synth/ivsig.py {M}/ && cp synth/iv_hist_seed.json {M}/ 2>/dev/null || true")
    sh(f"cd {H}/synth-subnet && (pip install -q -r requirements.txt || pip install -q bittensor bittensor_wallet requests pydantic properscoring python-dotenv sqlalchemy) 2>&1 | tail -2")
    sh(f"cd {H}/synth-subnet && PYTHONPATH=. python -u {os.path.abspath(__file__)} run")
else:
    import json, numpy as np, push_miner as P
    from synth.miner import live_sim as S
    t0 = time.time(); tot = {}; HS = {"1h": [5, 15, 30, 60], "24h": [1, 6, 36, 288]}
    for rnd in (0, 1):
        for comp, assets in (("1h", P.A1H), ("24h", P.A24)):
            for a in assets:
                T = int(time.time() // 60 * 60 + 180); t = time.time(); si, js = P.build(comp, a, T); dt = time.time() - t; o = json.loads(js); x = np.array([[q["price"] if isinstance(q, dict) else q for q in p] for p in o[2:]], float); r = np.log(x / x[:, [0]])
                if rnd: tot.setdefault(comp, []).append(dt)
                j = HS[comp]; tick = S._nf_mod.G.tick_of(a, x[0, 0]); print(rnd, comp, a, f"{dt:.1f}s", x.shape, "start", x[0, 0], "sd %", (100 * r[:, j].std(0)).round(3).tolist(), "unchanged", (r[:, j] == 0).mean(0).round(3).tolist(), "tick", tick, "on grid", bool(np.abs(x / tick - np.round(x / tick)).max() < 1e-3), flush=True)
    print("second round seconds:", {k: (round(sum(v), 1), round(max(v), 1)) for k, v in tot.items()}, "total", round(time.time() - t0), "s; 24h lead", P.COMP["24h"]["lead"])
    ts = lambda s: int(__import__("pandas").Timestamp(s, tz="UTC").timestamp()); G = S._nf_mod.G
    print("widths tomorrow 13:15 (1h):", G.widths("1h", ts("2026-12-23T13:15"), G.HS["1h"]), "| 13:04 (24h):", G.widths("24h_eq", ts("2026-12-23T13:04"), G.HS["24h_eq"]), "| normal:", G.widths("1h", ts("2026-12-23T10:00"), G.HS["1h"]))
    S._nf_mod.forecast = lambda *a, **k: 1 / 0; si, js = P.build("1h", "BTC", int(time.time() // 60 * 60 + 180)); print("fallback works:", len(json.loads(js)) == 1002); print("done")
