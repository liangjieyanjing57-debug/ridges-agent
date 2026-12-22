#!/usr/bin/env bash
# SN50 miner: new forecaster (package v2, 2026-12-22) for all three pots. Run as ubuntu on the server that runs synth-push:
#   bash deploy_nf2.sh
# Downloads the package, checks its sha256, keeps a backup, installs, builds all 18 forecasts with the NEW model, sends one real
# test round, restarts synth-push. If any check fails, the previous files are put back and the service is not restarted.
# SN11 is not touched.
set -euo pipefail
REL="https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent/227fc00cdfac35ad684d59518b14f10190bd42cb/nf2.tar.gz"
SHA="fdff4f5befe034be46b5323af96f2adf595e8df97a26c6de6b81aa3f1270cc76"
export PATH="$HOME/.local/bin:$PATH"
cd "$HOME/synth-subnet"
D=synth/miner; PY=.venv/bin/python; BK=$D/backup_before_nf2; TMP="$(mktemp -d)"

echo "== 1/6 download + sha256 check"
curl -fsSL "$REL" -o "$TMP/nf2.tar.gz"
echo "$SHA  $TMP/nf2.tar.gz" | sha256sum -c - || { echo "SHA MISMATCH - nothing changed"; exit 1; }
tar xzf "$TMP/nf2.tar.gz" -C "$TMP"

echo "== 2/6 file reader for the scorer's public price history (pyarrow)"
$PY -c "import pyarrow" 2>/dev/null || uv pip install -q --python $PY pyarrow
$PY -c "import pyarrow, pandas, numpy; print('pyarrow', pyarrow.__version__, 'pandas', pandas.__version__, 'numpy', numpy.__version__)"

echo "== 3/6 backup current files to $BK"
mkdir -p "$BK"
if [ -f "$BK/live_sim.py" ]; then echo "backup already there (kept: it holds the files from before the first run)"
else cp -p "$D/live_sim.py" "$BK/live_sim.py"; cp -p push_miner.py "$BK/push_miner.py"; fi
sha256sum "$BK/live_sim.py" "$BK/push_miner.py" | cut -c1-12 | tr '\n' ' '; echo "(before)"

restore() {
  echo "!! a check failed - putting the previous files back (service not restarted, it keeps running the previous model)"
  cp -p "$BK/live_sim.py" "$D/live_sim.py"; cp -p "$BK/push_miner.py" push_miner.py
  exit 1
}
trap restore ERR

echo "== 4/6 install"
rm -rf "$D/nf"; cp -r "$TMP/nf" "$D/nf"; cp "$TMP/live_sim.py" "$D/live_sim.py"; cp "$TMP/push_miner.py" push_miner.py

echo "== 5/6 build all 18 forecasts with the new model (the first time it downloads price history: 5 to 10 minutes)"
PYTHONPATH=. nice -n 19 $PY -u - <<'PY'
import json, time, sys
import numpy as np, push_miner as P
from synth.miner import live_sim as S
bad = 0; t0 = time.time()
for comp, assets in (("1h", P.A1H), ("24h", P.A24)):
    c = P.COMP[comp]
    for a in assets:
        T = int(time.time() // 60 * 60 + 180); t = time.time()
        try:
            x = S._nf_paths(a, P.iso(T), c["ti"], c["tl"])                       # raises if the new model has any problem
            si, js = P.build(comp, a, T); n = len(json.loads(js)); sd = np.log(x[:, -1] / x[:, 0]).std() * 100
            ok = n == 1002 and x.shape == (1000, c["tl"] // c["ti"] + 1) and 0.02 < sd < 30
            print(f"{'ok ' if ok else 'BAD'} {comp:3s} {a:6s} start {x[0, 0]:<10.6g} size at the end {sd:.2f}%  {time.time() - t:.1f}s", flush=True); bad += not ok
        except Exception as e:
            print(f"BAD {comp} {a}: {e!r}"[:300], flush=True); bad += 1
print("ALL 18 OK" if not bad else f"{bad} FAILED", f"in {time.time() - t0:.0f}s"); sys.exit(1 if bad else 0)
PY

if [ "${NF2_REHEARSAL:-0}" = "1" ]; then trap - ERR; echo "rehearsal: no real send, no service restart"; exit 0; fi
echo "== 6/6 send one real 1h BTC forecast, then restart the service"
PYTHONPATH=. nice -n 19 $PY -u push_miner.py --hotkey synth --selftest
trap - ERR
sudo systemctl restart synth-push
sleep 5
systemctl is-active synth-push
echo "DONE. To go back to the previous model at any time:"
echo "cd ~/synth-subnet && cp -p $BK/live_sim.py $D/live_sim.py && cp -p $BK/push_miner.py push_miner.py && sudo systemctl restart synth-push"
