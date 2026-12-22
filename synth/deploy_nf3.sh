#!/usr/bin/env bash
# SN50 miner: forecaster version 3 (2026-12-23) for all three pots. Run as ubuntu on the server that runs synth-push:
#   NFKEY=<key from the chat> bash deploy_nf3.sh
# Downloads the encrypted package, checks its sha256, unpacks it, keeps a backup, installs next to version 2 (which stays as the fallback), builds all 18
# forecasts with the NEW model, measures the busiest minute of the hour, sends one real test round, restarts synth-push. If any
# check fails, the previous files are put back and the service is not restarted. SN11 is not touched.
set -euo pipefail
REL="https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent/dfe5d63dd0d12df114e655026250a37f754ceb20/nf.enc"
SHA="0faf70f5241bfb3e58689314b0288fc6661896aa0b14583742a46a4cf665f208"
TAR="dca01b1a2374f0240b5012a0e5e93448300cb7c5d1084964d0b712ac777875fa"
[ -n "${NFKEY:-}" ] || { echo "NFKEY is missing - please copy the WHOLE command from the chat. Nothing changed."; exit 1; }
export PATH="$HOME/.local/bin:$PATH"
cd "$HOME/synth-subnet"
D=synth/miner; PY=.venv/bin/python; BK=$D/backup_before_nf3; TMP="$(mktemp -d)"

echo "== 1/6 download + sha256 check"
curl -fsSL "$REL" -o "$TMP/nf.enc"
echo "$SHA  $TMP/nf.enc" | sha256sum -c - || { echo "SHA MISMATCH - nothing changed"; exit 1; }
export NFKEY; openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -in "$TMP/nf.enc" -out "$TMP/nf3.tar.gz" -pass env:NFKEY 2>/dev/null || { echo "WRONG KEY - please copy the whole command again. Nothing changed."; exit 1; }
echo "$TAR  $TMP/nf3.tar.gz" | sha256sum -c - || { echo "WRONG KEY OR FILE - nothing changed"; exit 1; }
tar xzf "$TMP/nf3.tar.gz" -C "$TMP"

echo "== 2/6 libraries"
$PY -c "import pyarrow" 2>/dev/null || uv pip install -q --python $PY pyarrow
$PY -c "import pyarrow, pandas, numpy; print('pyarrow', pyarrow.__version__, 'pandas', pandas.__version__, 'numpy', numpy.__version__)"

echo "== 3/6 backup current files to $BK"
mkdir -p "$BK"
if [ -f "$BK/live_sim.py" ]; then echo "backup already there (kept: it holds the files from before the first run)"
else cp -p "$D/live_sim.py" "$BK/live_sim.py"; cp -p push_miner.py "$BK/push_miner.py"; fi
sha256sum "$BK/live_sim.py" "$BK/push_miner.py" | cut -c1-12 | tr '\n' ' '; echo "(before)"

restore() {
  echo "!! a check failed - putting the previous files back (service not restarted, it keeps running the previous model)"
  cp -p "$BK/live_sim.py" "$D/live_sim.py"; cp -p "$BK/push_miner.py" push_miner.py; rm -rf "$D/nf3"
  exit 1
}
trap restore ERR

echo "== 4/6 install"
rm -rf "$D/nf3"; cp -r "$TMP/nf3" "$D/nf3"; cp "$TMP/live_sim.py" "$D/live_sim.py"; cp "$TMP/push_miner.py" push_miner.py

echo "== 5/6 build all 18 forecasts with the new model (the first time it downloads second bars and price history: a few minutes)"
PYTHONPATH=. nice -n 19 $PY -u - <<'PY'
import json, time, sys
import numpy as np, push_miner as P
from synth.miner import live_sim as S
bad = 0; t0 = time.time()
try: S._nf3_paths("BTC", P.iso(int(time.time() // 60 * 60)), 60, 3600)
except Exception as e: print(f"first try: {e!r}"[:300])
import importlib; N = importlib.import_module("nf3.live"); print("second bars, blocks per coin:", N.warm(), f"{time.time() - t0:.0f}s", flush=True); N._mic.clear()
def one(comp, a, T):
    c = P.COMP[comp]; x = S._nf3_paths(a, P.iso(T), c["ti"], c["tl"]); si, js = P.build(comp, a, T); return x, len(json.loads(js))      # raises if the new model has any problem
for comp, assets in (("1h", P.A1H), ("24h", P.A24)):
    c = P.COMP[comp]
    for a in assets:
        T = int(time.time() // 60 * 60); t = time.time()
        try:
            x, n = one(comp, a, T); r = np.log(x[:, -1] / x[:, 0]); q = np.quantile(np.abs(r), .68) * 100; ok = n == 1002 and x.shape == (1000, c["tl"] // c["ti"] + 1) and 0.01 < q < 30
            print(f"{'ok ' if ok else 'BAD'} {comp:3s} {a:6s} start {x[0, 0]:<10.6g} typical move at the end {q:.2f}%  {time.time() - t:.1f}s", flush=True); bad += not ok
        except Exception as e:
            print(f"BAD {comp} {a}: {e!r}"[:300], flush=True); bad += 1
m = N._mic.get("m") or {}; print("coins with second bars:", sorted(m)); bad += len(m) < 4
if not bad:
    T = int(time.time() // 60 * 60); t = time.time(); N._mic.clear()
    for comp, a in [("24h", "XAU"), ("24h", "AAPLX")] + [("1h", a) for a in P.A1H] + [("24h", "BTC")]: P.build(comp, a, T)
    s = time.time() - t; print(f"busiest minute of the hour: 8 forecasts in {s:.1f}s ({'ok' if s < 25 else 'TOO SLOW'})"); bad += s >= 25
print("ALL 18 OK" if not bad else f"{bad} FAILED", f"in {time.time() - t0:.0f}s"); sys.exit(1 if bad else 0)
PY

if [ "${NF3_REHEARSAL:-0}" = "1" ]; then trap - ERR; echo "rehearsal: no real send, no service restart"; exit 0; fi
echo "== 6/6 send one real 1h BTC forecast, then restart the service"
PYTHONPATH=. nice -n 19 $PY -u push_miner.py --hotkey synth --selftest
trap - ERR
sudo systemctl restart synth-push
sleep 5
systemctl is-active synth-push
echo "DONE. To go back to version 2 at any time:"
echo "cd ~/synth-subnet && cp -p $BK/live_sim.py $D/live_sim.py && cp -p $BK/push_miner.py push_miner.py && sudo systemctl restart synth-push"
