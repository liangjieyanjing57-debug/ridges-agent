"""Rehearsal of synth/deploy_nf31.sh in a copy of the server: official repo commit, locked environment (uv sync), versions 2 and 3
installed the way they were on the server; then the update, the update again (backup must be kept), a round trip to the backup, and a
broken update (previous files must come back and still answer)."""
import os, subprocess
src = open("synth/lab/e2e4.py").read(); i = src.index('print("=========== first run")'); exec(compile(src[:i], "server copy", "exec"), globals())
print("=========== version 3 as on the server"); sh(f"bash {S}", show=14)
U = os.path.abspath("synth/deploy_nf31.sh"); L = "cd $HOME/synth-subnet && sha256sum synth/miner/nf3/engine.py synth/miner/nf3/live.py synth/miner/backup_before_nf31/*.py | cut -c1-90; ls synth/miner/nf3 | tr '\\n' ' '"
print("=========== the update, first run"); sh(f"bash {U}"); sh(L); print("=========== second run"); sh(f"bash {U}", show=45); sh(L)
A = '''cd $HOME/synth-subnet && PYTHONPATH=. .venv/bin/python - <<'PY'
import json, time, push_miner as P
T = int(time.time() // 60 * 60); si, js = P.build("1h", "ETH", T); print("answer with", len(json.loads(js)), "entries")
PY'''
print("=========== damaged cache files: version 3 itself must still answer"); sh("""cd $HOME && ls .synth_nf3 | tr '\\n' ' '; for f in BTC.parquet BTC_blocks.parquet SOL_blocks.parquet; do echo broken > .synth_nf3/$f; done; cd synth-subnet && PYTHONPATH=. .venv/bin/python - <<'PY'
import time
from synth.miner import live_sim as S
import push_miner as P
for a in ("BTC", "SOL"): t = time.time(); x = S._nf3_paths(a, P.iso(int(time.time() // 60 * 60)), 60, 3600); print("version 3 answers", a, x.shape, f"{time.time() - t:.0f}s")
PY
ls .synth_nf3 2>/dev/null; ls $HOME/.synth_nf3 | grep -c tmp || true""")
print("=========== back to version 3 with the printed command"); sh("cd $HOME/synth-subnet && cp -p synth/miner/backup_before_nf31/engine.py synth/miner/backup_before_nf31/live.py synth/miner/nf3/"); sh(L); sh(A)
print("=========== broken update: the previous files must come back"); b = open(U).read(); k = b.index('echo "== 5/6'); open("broken31.sh", "w").write(b[:k] + 'echo "raise RuntimeError(1)" >> "$D/nf3/engine.py"\n' + b[k:]); rc = sh("bash " + os.path.abspath("broken31.sh"), ok=False, show=30); print("exit code", rc); sh(L); sh(A)
print("done")
