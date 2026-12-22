"""Rehearsal of synth/deploy_nf3.sh in a copy of the server: same official repo commit, same locked environment (uv sync), version 2
in place as it is on the server now; then the script again (backup must be kept), and once with a broken package (files must come
back). At the end: does the fallback chain work when version 3 is broken?"""
import os, subprocess, sys
H = os.path.abspath("srv"); os.makedirs(H, exist_ok=True); env = dict(os.environ, HOME=H, NF3_REHEARSAL="1"); [env.pop(k, None) for k in ("PYTHONPATH", "VIRTUAL_ENV")]
def sh(c, ok=True, show=60):
    r = subprocess.run(["bash", "-c", c], env=env, capture_output=True, text=True); t = (r.stdout + r.stderr).strip().split("\n"); print("\n".join(x[:220] for x in t[-show:]), flush=True)
    if ok and r.returncode: raise SystemExit(f"failed: {c[:80]}")
    return r.returncode
old = "2f48cbf74b25e7331e45fb7b99444b72e29d1c9a"; raw = "https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent"
sh("curl -LsSf https://astral.sh/uv/install.sh | sh 2>&1 | tail -1"); sh('export PATH="$HOME/.local/bin:$PATH"; cd $HOME && git clone -q https://github.com/synthdataco/synth-subnet synth-subnet && cd synth-subnet && git checkout -q 769abfd && uv sync -q 2>&1 | tail -3; uv pip install -q --python .venv/bin/python pyarrow; .venv/bin/python -V')
sh(f"cd $HOME/synth-subnet && curl -fsSL {raw}/fa037d0/synth/modeling.py -o synth/miner/modeling.py && curl -fsSL {raw}/{old}/synth/ivsig.py -o synth/miner/ivsig.py && curl -fsSL {raw}/{old}/synth/iv_hist_seed.json -o synth/miner/iv_hist_seed.json && mkdir -p /tmp/n2 && curl -fsSL {raw}/227fc00cdfac35ad684d59518b14f10190bd42cb/nf2.tar.gz | tar xz -C /tmp/n2 && cp -r /tmp/n2/nf synth/miner/nf && cp /tmp/n2/live_sim.py synth/miner/ && cp /tmp/n2/push_miner.py . && sha256sum synth/miner/live_sim.py push_miner.py | cut -c1-20")
S = os.path.abspath("synth/deploy_nf3.sh"); print("=========== first run"); sh(f"bash {S}"); print("=========== second run"); sh(f"bash {S}")
print("=========== version 3 broken after the install: version 2 must answer")
sh('''cd $HOME/synth-subnet && mv synth/miner/nf3/models/m_1h/meta.json /tmp/meta_1h.json && PYTHONPATH=. .venv/bin/python - <<'PY'
import json, time, push_miner as P
T = int(time.time() // 60 * 60 + 120); si, js = P.build("1h", "ETH", T); print("answer with", len(json.loads(js)), "entries")
PY
mv /tmp/meta_1h.json synth/miner/nf3/models/m_1h/meta.json''')
print("=========== broken package: the previous files must come back")
b = open(S).read(); i = b.index('echo "== 5/6'); open("broken.sh", "w").write(b[:i] + 'rm -f "$D/nf3/models/m_1h/meta.json"\n' + b[i:]); sh("rm -rf $HOME/synth-subnet/synth/miner/backup_before_nf3 && cp /tmp/n2/live_sim.py $HOME/synth-subnet/synth/miner/ && cp /tmp/n2/push_miner.py $HOME/synth-subnet/"); rc = sh("bash " + os.path.abspath("broken.sh"), ok=False, show=30); print("exit code", rc); sh("cd $HOME/synth-subnet && sha256sum synth/miner/live_sim.py push_miner.py synth/miner/backup_before_nf3/*.py | cut -c1-90; ls synth/miner | tr '\\n' ' '")
print("done")
