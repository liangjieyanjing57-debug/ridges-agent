"""Rehearsal of synth/deploy_nf2.sh in a copy of the server: same official repo commit, same locked environment (uv sync), our
previous files in place; then the script again (backup must be kept), and once with a broken package (files must be put back)."""
import os, subprocess, sys
H = os.path.abspath("srv"); os.makedirs(H, exist_ok=True); env = dict(os.environ, HOME=H, NF2_REHEARSAL="1"); [env.pop(k, None) for k in ("PYTHONPATH", "VIRTUAL_ENV")]
def sh(c, ok=True, show=60):
    r = subprocess.run(["bash", "-c", c], env=env, capture_output=True, text=True); t = (r.stdout + r.stderr).strip().split("\n"); print("\n".join(x[:220] for x in t[-show:]), flush=True)
    if ok and r.returncode: raise SystemExit(f"failed: {c[:80]}")
    return r.returncode
old = "2f48cbf74b25e7331e45fb7b99444b72e29d1c9a"
sh("curl -LsSf https://astral.sh/uv/install.sh | sh 2>&1 | tail -1"); sh('export PATH="$HOME/.local/bin:$PATH"; cd $HOME && git clone -q https://github.com/synthdataco/synth-subnet synth-subnet && cd synth-subnet && git checkout -q 769abfd && uv sync -q 2>&1 | tail -3; .venv/bin/python -V; .venv/bin/python -c "import pyarrow" 2>&1 | tail -1')
raw = "https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent"
sh(f"cd $HOME/synth-subnet && curl -fsSL {raw}/{old}/synth/live_sim.py -o synth/miner/live_sim.py && curl -fsSL {raw}/{old}/synth/push_miner.py -o push_miner.py && curl -fsSL {raw}/fa037d0/synth/modeling.py -o synth/miner/modeling.py && curl -fsSL {raw}/{old}/synth/ivsig.py -o synth/miner/ivsig.py && curl -fsSL {raw}/{old}/synth/iv_hist_seed.json -o synth/miner/iv_hist_seed.json && sha256sum synth/miner/live_sim.py push_miner.py | cut -c1-20")
S = os.path.abspath("synth/deploy_nf2.sh"); print("=========== first run"); sh(f"bash {S}"); print("=========== second run"); sh(f"bash {S}")
print("=========== broken package: the previous files must come back")
b = open(S).read(); i = b.index('echo "== 5/6'); open("broken.sh", "w").write(b[:i] + 'rm -f "$D/nf/models/m_1h/meta.json"\n' + b[i:]); rc = sh("bash " + os.path.abspath("broken.sh"), ok=False, show=30); print("exit code", rc); sh("cd $HOME/synth-subnet && sha256sum synth/miner/live_sim.py push_miner.py synth/miner/backup_before_nf2/*.py | cut -c1-90")
print("done")
