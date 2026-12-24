#!/bin/bash
# rehearsal of the setup on a throwaway Mac: public code, a placeholder instead of a key, a stand-in instead of the last step
set -x; sw_vers; uname -m; /bin/bash --version | head -1; C="$HOME/carbon116"; W="$HOME/.bittensor/wallets/miner/hotkeys"; mkdir -p "$W"
/bin/bash maccheck/setup.sh </dev/null; echo "RESULT setup without a key file: exit $?"
echo '{}' > "$W/carbon"; chmod 644 "$W/carbon"
time /bin/bash maccheck/setup.sh </dev/null; echo "RESULT setup: exit $?"; ls -la "$C" "$W"; du -sh "$C"
/bin/bash "$C/carbon" check </dev/null; echo "RESULT check with a placeholder: exit $?"
"$C/venv/bin/python" -c "
import os,sys; from pathlib import Path; from bittensor.keyfiles import Keyfile; from bittensor.sp_core import Keypair
p=Path(os.environ['HOME'])/'.bittensor/wallets/miner/hotkeys/carbon'; p.unlink(); Keyfile(p).set_keypair(Keypair.create_from_uri('//Alice'),encrypt=False,overwrite=True); print('public development key in place',oct(p.stat().st_mode))"
cp maccheck/stub.py "$C/code/scripts/submit_v3_mainnet.py"
/bin/bash "$C/carbon" check </dev/null; echo "RESULT check with the stand-in: exit $?"
echo no | /bin/bash "$C/carbon" send; echo "RESULT send, answered no: exit $?"
echo yes | /bin/bash "$C/carbon" send; echo "RESULT send with the stand-in: exit $?"
/bin/bash "$C/carbon" log; /bin/bash "$C/carbon"; ls -la "$C/log"; cat "$C"/log/*.signer | tail -20
/bin/bash maccheck/setup.sh </dev/null; echo "RESULT setup again (must fetch the official code anew): exit $?"
"$C/venv/bin/python" -B maccheck/net.py "$C/code"; echo "RESULT public reads: exit $?"
[ -n "${SHORT:-}" ] && exit 0
mkdir -p "$RUNNER_TEMP/full" && curl -sfL --retry 4 https://codeload.github.com/carbonphysicsai/Carbon/tar.gz/f07d0dd1fa354ed1c7517092af6a3fdfcb5634ab | tar xz -C "$RUNNER_TEMP/full" --strip-components=1
"$C/uv" pip install -q --python "$C/venv/bin/python" pytest==9.1.1; cd "$RUNNER_TEMP/full"
PYTHONWARNINGS=ignore PYTHONDONTWRITEBYTECODE=1 "$C/venv/bin/python" -B -m pytest -q -p no:cacheprovider tests/cpu/test_submit_v3_stage_then_preflight.py tests/cpu/test_external_signer.py tests/cpu/test_miner_signer_fee_burn.py tests/cpu/test_direct_source_submission.py tests/cpu/test_direct_submission.py tests/cpu/test_chain_fee_burns.py tests/cpu/test_fee_burn_tx_version.py 2>&1 | tail -40; echo "RESULT official tests done"
