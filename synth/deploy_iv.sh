#!/usr/bin/env bash
# SN50 miner: deploy the 24h crypto implied-vol update (files from commit b9587aa).
# Downloads to a temp dir, checks sha256, backs up the current files, installs, tests, restarts synth-push.
# If any check fails the previous files are put back and the service is left as it was.
set -euo pipefail
C=b9587aa
B="https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent/$C/synth"
D="$HOME/synth-subnet/synth/miner"
BK="$D/backup_before_iv"
TMP="$(mktemp -d)"
declare -A SHA=(
  [modeling.py]=0af98260e6e333e3addcd4551d6503205cc34fddd65ad373b641d6b6f876e120
  [live_sim.py]=28fb06c980c301e2f52706b262e2c19be8eb0fa0f071f9eb6f15cfd200299787
  [ivsig.py]=5316bf6e549dc5b2d4c91acaab39a36c030c7e04e9bcbb85788db0e67f0c1d89
  [iv_hist_seed.json]=185aa27fc911ec00d11040ba35bc434eddab4f653c7eec2ab41819419aab9649
)
cd "$HOME/synth-subnet"

echo "== 1/5 download + sha256 check"
for f in modeling.py live_sim.py ivsig.py iv_hist_seed.json; do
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
  rm -f "$D/ivsig.py" "$D/iv_hist_seed.json"
  exit 1
}
for f in modeling.py live_sim.py ivsig.py iv_hist_seed.json; do cp "$TMP/$f" "$D/$f"; done
trap restore ERR

echo "== 3/5 implied-vol signal from Deribit (expect two numbers per line; None = Deribit not reachable)"
PYTHONPATH=. .venv/bin/python -c "from synth.miner import live_sim as L; L._iv_setup(); print('iv BTC', L.model.IV_GAP('BTC', 'now')); print('iv ETH', L.model.IV_GAP('ETH', 'now'))"

echo "== 4/5 build one 24h SOL forecast (expect 1000)"
PYTHONPATH=. .venv/bin/python -c "import pandas as pd; from synth.miner import live_sim as L; t=(pd.Timestamp.now(tz='UTC').ceil('min')+pd.Timedelta(minutes=3)).isoformat(); p=L.generate_simulations('SOL', t, 300, 86400, 1000); print('SOL 24h paths', len(p))"

echo "== 5/5 selftest + restart"
PYTHONPATH=. .venv/bin/python -u push_miner.py --hotkey synth --selftest
trap - ERR
sudo systemctl restart synth-push
sleep 3
systemctl is-active synth-push
echo "DONE. Roll back if ever needed:"
echo "cp $BK/modeling.py $BK/live_sim.py $D/ && sudo systemctl restart synth-push"
