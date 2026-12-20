#!/usr/bin/env bash
# SN50 miner: deploy the 1h implied-vol update (modeling.py + live_sim.py from commit 250f5e2).
# Needs the 24h update (ivsig.py, iv_hist_seed.json) already installed. Downloads to a temp dir, checks sha256,
# backs up the current two files, installs, tests, restarts synth-push. On any failed check the previous
# two files are put back and the service is not restarted.
set -euo pipefail
C=250f5e2
B="https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent/$C/synth"
D="$HOME/synth-subnet/synth/miner"
BK="$D/backup_before_iv1h"
TMP="$(mktemp -d)"
declare -A SHA=(
  [modeling.py]=61e3f2481968be1eb02367a2032cc2b63701314ab9fcacc9d048099bd77960f5
  [live_sim.py]=35ab5ac1b055b82bfcdeeec38910d0c44c082579389726280bf28a8effb64c7d
)
cd "$HOME/synth-subnet"
[ -f "$D/ivsig.py" ] || { echo "ivsig.py missing: run deploy_iv.sh first - nothing changed"; exit 1; }

echo "== 1/5 download + sha256 check"
for f in modeling.py live_sim.py; do
  curl -fsSL "$B/$f" -o "$TMP/$f"
  got="$(sha256sum "$TMP/$f" | cut -d' ' -f1)"
  if [ "$got" != "${SHA[$f]}" ]; then echo "SHA MISMATCH $f ($got) - nothing changed"; exit 1; fi
  echo "ok ${got:0:12}  $f"
done

echo "== 2/5 backup current files to $BK"
mkdir -p "$BK"
if [ -f "$BK/modeling.py" ]; then echo "backup already there (kept: it holds the files from before the first run)"
else for f in modeling.py live_sim.py; do cp -p "$D/$f" "$BK/$f"; done; fi

restore() {
  echo "!! check failed - restoring the previous files (service not restarted)"
  cp -p "$BK/modeling.py" "$D/modeling.py"; cp -p "$BK/live_sim.py" "$D/live_sim.py"
  exit 1
}
for f in modeling.py live_sim.py; do cp "$TMP/$f" "$D/$f"; done
trap restore ERR

echo "== 3/5 implied-vol signal (expect two numbers per line; None = Deribit not reachable)"
PYTHONPATH=. .venv/bin/python -c "from synth.miner import live_sim as L; L._iv_setup(); print('iv BTC', L.model.IV_GAP('BTC', 'now')); print('iv ETH', L.model.IV_GAP('ETH', 'now')); print('1h weight', L.model.IV_ADJ_1H['K'])"

echo "== 4/5 build one 1h BTC and one 24h SOL forecast (expect 1002 each: start time + interval + 1000 paths)"
PYTHONPATH=. .venv/bin/python -c "import pandas as pd; from synth.miner import live_sim as L; t1=(pd.Timestamp.now(tz='UTC').ceil('min')+pd.Timedelta(minutes=2)).isoformat(); t24=(pd.Timestamp.now(tz='UTC').ceil('min')+pd.Timedelta(minutes=3)).isoformat(); print('BTC 1h', len(L.generate_simulations('BTC', t1, 60, 3600, 1000))); print('SOL 24h', len(L.generate_simulations('SOL', t24, 300, 86400, 1000)))"

echo "== 5/5 selftest + restart"
PYTHONPATH=. .venv/bin/python -u push_miner.py --hotkey synth --selftest
trap - ERR
sudo systemctl restart synth-push
sleep 3
systemctl is-active synth-push
echo "DONE. Roll back the 1h change if ever needed:"
echo "cp $BK/modeling.py $BK/live_sim.py $D/ && sudo systemctl restart synth-push"
