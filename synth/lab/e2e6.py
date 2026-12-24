"""Rehearsal of synth/deploy_nf40.sh in a copy of the server: versions 2, 3 and the update of 2026-12-23 installed the way they were on
the server; then version 4, version 4 again (backup must be kept), a round trip to the backup, and a broken package (previous files must
come back and still answer)."""
import os, subprocess
src = open("synth/lab/e2e4.py").read(); i = src.index('print("=========== first run")'); exec(compile(src[:i], "server copy", "exec"), globals())
print("=========== version 3 and its update as on the server"); sh(f"bash {S}", show=6); sh("bash " + os.path.abspath("synth/deploy_nf31.sh"), show=8)
U = os.path.abspath("synth/deploy_nf40.sh"); L = "cd $HOME/synth-subnet && cat synth/miner/nf3/engine.py synth/miner/nf3/live.py | sha256sum | cut -c1-12; cat synth/miner/backup_before_nf40/engine.py synth/miner/backup_before_nf40/live.py | sha256sum | cut -c1-12; ls synth/miner/nf3 synth/miner/nf3/models | wc -l; ls $HOME/.synth_nf3 | wc -l"
O = "https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent/0d4eed18b781fd06e2990d2b3c30866d624ddf88/synth/deploy_nf40.sh"
print("=========== the script of this morning, as it ran on the server at 04:05 UTC"); sh(f"curl -fsSL {O} -o $HOME/morning.sh"); print("exit code", sh("bash $HOME/morning.sh", ok=False, show=30)); sh(L)
if os.environ.get("W") == "gap": print("=========== the corrected script with nothing left over from the first try"); sh("rm -f $HOME/.synth_nf3/outside.npz")
print("=========== version 4, first run"); sh(f"bash {U}", show=70); sh(L)
if os.environ.get("W") == "gap": print("done"); raise SystemExit
print("=========== second run"); sh(f"bash {U}", show=60); sh(L)
A = '''cd $HOME/synth-subnet && PYTHONPATH=. .venv/bin/python - <<'PY'
import json, resource, time, push_miner as P
for a in ("ETH", "NVDAX"): T = int(time.time() // 60 * 60); t = time.time(); si, js = P.build("24h", a, T); print("answer", a, "with", len(json.loads(js)), "entries", f"{time.time() - t:.1f}s")
print("memory", resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024, "MB")
PY'''
print("=========== a service loop of three rounds in one process"); sh('''cd $HOME/synth-subnet && PYTHONPATH=. timeout 1500 .venv/bin/python - <<'PY'
import json, resource, time, push_miner as P
from synth.miner import live_sim as S
n = 0
while n < 3:
    T = int(time.time() // 300 * 300) + 300; time.sleep(max(0, T - 43 - time.time())); t = time.time()
    for a in P.A1H: P.build("1h", a, T)
    import importlib; N = importlib.import_module("nf3.live"); s = time.time() - t; print(time.strftime("%H:%M:%S", time.gmtime(T)), "five coins in", f"{s:.1f}s", N.ready()[1], flush=True); n += 1
print("memory", resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024, "MB")
PY'''); sh(A)
print("=========== damaged cache file of the new part: the forecast must still come"); sh("for f in $HOME/.synth_nf3/*.npz; do echo broken > $f; done"); sh(A)
print("=========== back to version 3 with the printed command"); sh("cd $HOME/synth-subnet && B=synth/miner/backup_before_nf40 && cp -p $B/engine.py $B/live.py $B/adapt.py synth/miner/nf3/ && cp -p $B/adapt_seed.npz synth/miner/nf3/models/"); sh(L); sh(A)
print("=========== broken package: the previous files must come back"); b = open(U).read(); k = b.index('echo "== 6/7'); open("broken40.sh", "w").write(b[:k] + 'echo "raise RuntimeError(1)" >> "$D/nf3/engine.py"\n' + b[k:]); rc = sh("bash " + os.path.abspath("broken40.sh"), ok=False, show=40); print("exit code", rc); sh(L); sh(A)
print("done")
