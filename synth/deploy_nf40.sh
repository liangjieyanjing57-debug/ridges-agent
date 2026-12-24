#!/usr/bin/env bash
# SN50 miner: forecaster version 4. Run as ubuntu on the server that runs synth-push:
#   NFKEY=<key from the chat> bash deploy_nf40.sh
# Downloads the encrypted package, checks its sha256, keeps a backup, replaces a few files of version 3, prepares the
# new part, builds all 18 forecasts, measures the busiest minute of the hour, sends one real test round, restarts synth-push.
# If any check fails, the previous files are put back and the service is not restarted. SN11 is not touched.
set -euo pipefail
REL="https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent/ae3ad0abb8cf8b81d453ceda92cd37fe4def8a83/nf40.enc"
SHA="87f50b169ddee1956726ab6fe29438228b2e6a9ab78864fce79d6a2568f851b0"
TAR="47d02f6f88289c8e90dba26fdeca3c986fd722a6ee0673513883c356559fdba0"
[ -n "${NFKEY:-}" ] || { echo "NFKEY is missing - please copy the WHOLE command from the chat. Nothing changed."; exit 1; }
export PATH="$HOME/.local/bin:$PATH"
cd "$HOME/synth-subnet"
D=synth/miner; PY=.venv/bin/python; BK=$D/backup_before_nf40; TMP="$(mktemp -d)"
OLD="979675282a6a0d53e8714628fd139d2554be703c0d7acc35caf12b08532751ed"
[ -f "$D/nf3/adapt.py" ] || { echo "the version of 2026-12-23 is not installed here - nothing changed"; exit 1; }

echo "== 1/7 download + sha256 check"
curl -fsSL "$REL" -o "$TMP/up.enc"
echo "$SHA  $TMP/up.enc" | sha256sum -c - || { echo "SHA MISMATCH - nothing changed"; exit 1; }
export NFKEY; openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -in "$TMP/up.enc" -out "$TMP/up.tar.gz" -pass env:NFKEY 2>/dev/null || { echo "WRONG KEY - please copy the whole command again. Nothing changed."; exit 1; }
echo "$TAR  $TMP/up.tar.gz" | sha256sum -c - || { echo "WRONG KEY OR FILE - nothing changed"; exit 1; }
mkdir "$TMP/up"; tar xzf "$TMP/up.tar.gz" -C "$TMP/up"

echo "== 2/7 installed version"
NOW="$(cat "$D/nf3/engine.py" "$D/nf3/live.py" | sha256sum | cut -d' ' -f1)"; NEW="$(cat "$TMP/up/nf3/engine.py" "$TMP/up/nf3/live.py" | sha256sum | cut -d' ' -f1)"
if [ "$NOW" = "$OLD" ]; then echo "version 3 with the update of 2026-12-23"; elif [ "$NOW" = "$NEW" ]; then echo "version 4 is already in place - it is installed again"; else echo "unexpected files in nf3 - nothing changed"; exit 1; fi

echo "== 3/7 backup current files to $BK"
mkdir -p "$BK"
if [ -f "$BK/engine.py" ]; then echo "backup already there (kept: it holds the files from before the first run)"; else cp -p "$D/nf3/engine.py" "$D/nf3/live.py" "$D/nf3/adapt.py" "$D/nf3/models/adapt_seed.npz" "$BK/"; fi
sha256sum "$BK/engine.py" "$BK/live.py" | cut -c1-12 | tr '\n' ' '; echo "(before)"

restore() {
  echo "!! a check failed - putting the previous files back (service not restarted, it keeps running the previous code)"
  cp -p "$BK/engine.py" "$BK/live.py" "$BK/adapt.py" "$D/nf3/"; cp -p "$BK/adapt_seed.npz" "$D/nf3/models/"
  exit 1
}
trap restore ERR

echo "== 4/7 install"
cp "$TMP/up/nf3/"*.py "$D/nf3/"; cp -r "$TMP/up/nf3/models/." "$D/nf3/models/"; rm -rf "$D/nf3/__pycache__"

echo "== 5/7 prepare the new part (one to ten minutes: after a pause the first new value can only be used once it is six minutes old)"
PYTHONPATH=. nice -n 19 $PY -u - <<'PY'
import sys, time, push_miner as P
from synth.miner import live_sim as S
try: S._nf3_paths("BTC", P.iso(int(time.time() // 60 * 60)), 60, 3600)
except Exception as e: print(f"first try: {e!r}"[:200])
import importlib; N = importlib.import_module("nf3.live"); t0 = time.time(); q, t = N.ready(); print(f"first look: {t}", flush=True); ok = q >= .35; m = 0; N.G.OUT.start()
while not ok and time.time() - t0 < 960:                                                       # no further downloads here: the background task fetches every five minutes
    time.sleep(15); F = N.G.OUT.market(int(time.time() // 60 * 60)); n = sum(v == v for v in F.values()); ok = n / len(F) >= .35
    if ok or time.time() - t0 >= 60 * (m + 1): m = int((time.time() - t0) // 60); print(f"{'ready' if ok else 'waiting'} after {time.time() - t0:.0f}s: {n} of {len(F)} values present", flush=True)
print("NEW PART OK" if ok else "NEW PART NOT READY"); sys.exit(0 if ok else 1)
PY

echo "== 6/7 build all 18 forecasts with the new model (about three minutes)"
PYTHONPATH=. nice -n 19 $PY -u - <<'PY'
import json, os, time, sys
import numpy as np, push_miner as P
from synth.miner import live_sim as S
bad = 0; t0 = time.time(); show = os.environ.get("NF3_REHEARSAL") != "1"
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
            print(f"{'ok ' if ok else 'BAD'} {comp:3s} {a:6s} " + (f"start {x[0, 0]:<10.6g} typical move at the end {q:.2f}%  " if show else "") + f"{time.time() - t:.1f}s", flush=True); bad += not ok
        except Exception as e:
            print(f"BAD {comp} {a}: {e!r}"[:300], flush=True); bad += 1
m = N._mic.get("m") or {}; print("coins with second bars:", sorted(m)); bad += len(m) < 4
q = N.G.ADAPT; print("daily step loaded:", q is not None, "| state of day", q and q.day, "| new part loaded:", N.G.OUT is not None); bad += q is None or N.G.OUT is None
if not bad:
    T = int(time.time() // 60 * 60); t = time.time(); N._mic.clear()
    for comp, a in [("24h", "XAU"), ("24h", "AAPLX")] + [("1h", a) for a in P.A1H] + [("24h", "BTC")]: P.build(comp, a, T)
    s = time.time() - t; print(f"busiest minute of the hour: 8 forecasts in {s:.1f}s ({'ok' if s < 25 else 'TOO SLOW'})"); bad += s >= 25
print("ALL 18 OK" if not bad else f"{bad} FAILED", f"in {time.time() - t0:.0f}s"); sys.exit(1 if bad else 0)
PY

if [ "${NF3_REHEARSAL:-0}" = "1" ]; then trap - ERR; echo "rehearsal: no real send, no service restart"; exit 0; fi
echo "== 7/7 send one real 1h BTC forecast, then restart the service"
PYTHONPATH=. nice -n 19 $PY -u push_miner.py --hotkey synth --selftest
trap - ERR
sudo systemctl restart synth-push
sleep 5
systemctl is-active synth-push
echo "DONE - version 4 is running. To go back to version 3:"
echo "cd ~/synth-subnet && cp -p $BK/engine.py $BK/live.py $BK/adapt.py $D/nf3/ && cp -p $BK/adapt_seed.npz $D/nf3/models/ && sudo systemctl restart synth-push"
