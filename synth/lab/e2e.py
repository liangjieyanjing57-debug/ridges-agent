"""End-to-end rehearsal of the server install: official miner repo + our files from the release, all 18 forecasts, the official
format check, timing, and the fallback when the new model is broken."""
import subprocess, os, sys, time
sh = lambda c: subprocess.run(c, shell=True, check=True)
if len(sys.argv) == 1:
    H = os.path.abspath("e2e"); os.makedirs(H, exist_ok=True)
    sh(f"cd {H} && (git clone -q --depth 1 https://github.com/synthdataco/synth-subnet.git || git clone -q --depth 1 https://github.com/mode-network/synth-subnet.git)")
    sh(f"cd {H} && curl -fsSL https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent/206ed8c8592d2fbd499d10cd0b646ae3f52f173c/nf.tar.gz -o nf.tar.gz && sha256sum nf.tar.gz && mkdir x && tar xzf nf.tar.gz -C x")
    M = f"{H}/synth-subnet/synth/miner"; sh(f"cp -r {H}/x/nf {H}/x/live_sim.py {M}/ && cp {H}/x/push_miner.py {H}/synth-subnet/ && cp synth/modeling.py synth/ivsig.py {M}/ && cp synth/iv_hist_seed.json {M}/ 2>/dev/null || true")
    sh(f"cd {H}/synth-subnet && (pip install -q -r requirements.txt || pip install -q bittensor bittensor_wallet requests pydantic properscoring python-dotenv sqlalchemy) 2>&1 | tail -2")
    sh(f"cd {H}/synth-subnet && PYTHONPATH=. python -u {os.path.abspath(__file__)} run")
else:
    import numpy as np, json, push_miner as P
    from synth.miner import live_sim as S
    print("24h lead", P.COMP["24h"]["lead"]); tot = {}
    for rnd in (0, 1):
        for comp, assets in (("1h", P.A1H), ("24h", P.A24)):
            for a in assets:
                T = int(time.time() // 60 * 60 + 180); t = time.time(); si, js = P.build(comp, a, T); dt = time.time() - t; o = json.loads(js); x = np.array([[q["price"] if isinstance(q, dict) else q for q in p] for p in o[2:]], float); r = np.log(x[:, -1] / x[:, 0])
                if rnd: tot.setdefault(comp, []).append(dt)
                print(rnd, comp, a, f"{dt:.1f}s", x.shape, "p0", x[0, 0], "sd end %.3f%%" % (100 * r.std()), "KB", len(js) // 1024, flush=True)
    print("second round seconds:", {k: (round(sum(v), 1), round(max(v), 1)) for k, v in tot.items()})
    S._nf_mod.forecast = lambda *a, **k: 1 / 0; si, js = P.build("1h", "BTC", int(time.time() // 60 * 60 + 180)); print("fallback works:", len(json.loads(js)) == 1002); print("done")
