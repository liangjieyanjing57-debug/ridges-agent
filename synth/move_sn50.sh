#!/usr/bin/env bash
# Move only the SN50 forecaster from the big server to a small one. Run on the NEW server (Ubuntu 24.04, x86-64, 2 CPUs, 4 GB):
#   bash move_sn50.sh prepare OLD_IP     as root: makes the user "ubuntu", installs tools, prints one line for the old server
#   bash move_sn50.sh copy    OLD_IP     copies program, price caches, hotkey and coldkeypub (never a coldkey), builds all 18 forecasts; sends nothing
#   bash move_sn50.sh switch  OLD_IP     stops sending on the old server, takes over the last files, starts sending here
#   bash move_sn50.sh back    OLD_IP     the other way round: stops here, starts again on the old server
# The old server is only read until "switch". SN11 on it is never touched.
set -euo pipefail
CMD="${1:-}"; OLD="${2:-}"; HK=synth; SVC=synth-push; H=/home/ubuntu
[[ "$CMD" =~ ^(prepare|copy|switch|back)$ && "$OLD" =~ ^[0-9]+(\.[0-9]+){3}$ ]] || { echo "usage: bash move_sn50.sh prepare|copy|switch|back OLD_IP"; exit 1; }

if [ "$CMD" = prepare ]; then
  [ "$(id -u)" = 0 ] || exec sudo bash "$0" "$@"
  [ "$(uname -m)" = x86_64 ] || { echo "STOP: this server is $(uname -m); an x86-64 server is needed"; exit 1; }
  export DEBIAN_FRONTEND=noninteractive; apt-get update -qq; apt-get install -y -qq rsync curl openssl git >/dev/null
  id ubuntu >/dev/null 2>&1 || adduser --disabled-password --gecos "" ubuntu >/dev/null
  echo "ubuntu ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/90-ubuntu; chmod 440 /etc/sudoers.d/90-ubuntu
  install -d -m 700 -o ubuntu -g ubuntu $H/.ssh
  if [ -f /root/.ssh/authorized_keys ] && [ ! -s $H/.ssh/authorized_keys ]; then install -m 600 -o ubuntu -g ubuntu /root/.ssh/authorized_keys $H/.ssh/authorized_keys; fi
  [ "$(free -m | awk '/^Mem/{print $2}')" -ge 7000 ] || [ -n "$(swapon --show)" ] || { fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap -q /swapfile && swapon /swapfile && echo "/swapfile none swap sw 0 0" >> /etc/fstab; }
  timedatectl set-ntp true 2>/dev/null || true
  [ -f $H/.ssh/id_ed25519 ] || sudo -u ubuntu ssh-keygen -q -t ed25519 -N "" -C sn50-move -f $H/.ssh/id_ed25519
  chmod 600 $H/.ssh/id_ed25519                                                            # some images give new files wider rights (default ACLs)
  install -m 755 -o ubuntu -g ubuntu "$0" $H/move_sn50.sh
  echo; echo "== PREPARED. Paste this ONE line on the OLD server ($OLD):"; echo
  echo "echo '$(cat $H/.ssh/id_ed25519.pub)' >> ~/.ssh/authorized_keys && echo KEY ADDED"; echo
  echo "== then here:"; echo "sudo -iu ubuntu bash move_sn50.sh copy $OLD"
  exit 0
fi

[ "$(id -un)" = ubuntu ] || { echo "run it as ubuntu:  sudo -iu ubuntu bash move_sn50.sh $CMD $OLD"; exit 1; }
SSH="ssh -o StrictHostKeyChecking=accept-new -o ConnectTimeout=15 -o BatchMode=yes"; R="ubuntu@$OLD"
$SSH "$R" true || { echo "STOP: cannot reach the old server with the key. Was the line of step 'prepare' pasted there?"; exit 1; }
pull() { rsync -a --delete-after -e "$SSH" "$R:$1" "$2"; }                                  # one directory
state() {                                                                                 # price caches, daily step, receipts
  for d in $($SSH "$R" 'cd ~ && ls -d .synth_nf3 .synth_nf .synth_cache synth_push 2>/dev/null' | tr '\n' ' '); do mkdir -p "$H/$d"; pull "$d/" "$H/$d/"; done
}

if [ "$CMD" = copy ]; then
  echo "== 1/4 program"; pull "synth-subnet/" "$H/synth-subnet/"
  mkdir -p $H/.local/share/uv $H/.local/bin; $SSH "$R" 'test -d ~/.local/share/uv/python' && pull ".local/share/uv/python/" "$H/.local/share/uv/python/"; rsync -a -e "$SSH" "$R:.local/bin/uv" $H/.local/bin/ 2>/dev/null || true
  echo "== 2/4 price caches"; state; du -sh $H/synth-subnet $H/.synth_nf3 2>/dev/null
  echo "== 3/4 hotkey and public coldkey (no coldkey)"; W=.bittensor/wallets/miner; mkdir -p $H/$W/hotkeys; chmod 700 $H/.bittensor
  rsync -a -e "$SSH" "$R:$W/hotkeys/$HK" "$H/$W/hotkeys/"; rsync -a -e "$SSH" "$R:$W/hotkeys/${HK}pub.txt" "$H/$W/hotkeys/" 2>/dev/null || true; rsync -a -e "$SSH" "$R:$W/coldkeypub.txt" "$H/$W/"; chmod 600 $H/$W/hotkeys/$HK
  [ ! -e $H/$W/coldkey ] || { echo "STOP: a coldkey file is here - delete it: rm $H/$W/coldkey"; exit 1; }
  cd $H/synth-subnet
  .venv/bin/python -c "import numpy, pandas, pyarrow, scipy, requests, bittensor_wallet" 2>/dev/null || { echo "(python packages are installed again)"; export PATH="$H/.local/bin:$PATH"; command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh; rm -rf .venv; uv sync -q; uv pip install -q --python .venv/bin/python pyarrow; }
  echo "== 4/4 build all 18 forecasts here, nothing is sent (about three minutes)"
  PYTHONPATH=. .venv/bin/python -u - <<'PY'
import json, resource, sys, time
import numpy as np, push_miner as P
from synth.miner import live_sim as S
bad = 0; t0 = time.time(); k = P.load_hotkey("synth"); print("clock:", P.sync_clock() and f"{P.OFFSET:+.2f}s from the server's clock")
try: S._nf3_paths("BTC", P.iso(int(time.time() // 60 * 60)), 60, 3600)
except Exception as e: print(f"first try: {e!r}"[:200])
for comp, assets in (("1h", P.A1H), ("24h", P.A24)):
    c = P.COMP[comp]
    for a in assets:
        t = time.time()
        for w in (0, 45):
            time.sleep(w); T = int(time.time() // 60 * 60)
            try: x = S._nf3_paths(a, P.iso(T), c["ti"], c["tl"]); si, js = P.build(comp, a, T); n = len(json.loads(js)); r = np.log(x[:, -1] / x[:, 0]); q = np.quantile(np.abs(r), .68) * 100; ok = n == 1002 and .01 < q < 30; m = f"typical move at the end {q:.2f}%"
            except Exception as e: ok, m = False, repr(e)[:200]
            if ok: break
        print("ok " if ok else "BAD", comp, a, m, f"{time.time() - t:.1f}s", flush=True); bad += not ok
T = int(time.time() // 60 * 60); t = time.time()
for comp, a in [("24h", "XAU"), ("24h", "AAPLX")] + [("1h", a) for a in P.A1H] + [("24h", "BTC")]: P.build(comp, a, T)
s = time.time() - t; print(f"busiest minute of the hour: 8 forecasts in {s:.1f}s ({'ok' if s < 30 else 'TOO SLOW'}); memory {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024} MB"); bad += s >= 30
print("ALL OK" if not bad else f"{bad} FAILED", f"in {time.time() - t0:.0f}s"); sys.exit(1 if bad else 0)
PY
  sudo tee /etc/systemd/system/$SVC.service >/dev/null <<UNIT
[Unit]
Description=SN50 push miner ($HK)
After=network-online.target
Wants=network-online.target
[Service]
User=ubuntu
WorkingDirectory=$H/synth-subnet
Environment=PYTHONPATH=.${SN50_ENDPOINT:+
Environment=SN50_ENDPOINT=$SN50_ENDPOINT}
ExecStart=$H/synth-subnet/.venv/bin/python -u push_miner.py --hotkey $HK
Restart=always
RestartSec=10
[Install]
WantedBy=multi-user.target
UNIT
  sudo systemctl daemon-reload; echo "== COPIED AND TESTED. Nothing is sent from here yet. To switch:"; echo "bash move_sn50.sh switch $OLD"
  exit 0
fi

quiet() { while :; do m=$(( $(date +%s) / 60 % 60 )); s=$(( $(date +%s) % 60 )); q=$(( m % 15 )); [ $m -ge 5 ] && [ $q -ge 1 ] && [ $q -le 10 ] && break; echo "waiting for a gap between two rounds ($(date -u +%H:%M:%S) UTC)"; sleep $(( 61 - s )); done; }
if [ "$CMD" = switch ]; then
  [ -f /etc/systemd/system/$SVC.service ] || { echo "run 'copy' first"; exit 1; }
  quiet; $SSH "$R" "sudo systemctl disable --now $SVC && systemctl is-active $SVC || true"
  [ "$($SSH "$R" "systemctl is-active $SVC || true")" != active ] || { echo "STOP: the old server still sends. Nothing changed here."; exit 1; }
  state; sudo systemctl enable --now $SVC; sleep 5; echo "here: $(systemctl is-active $SVC)"
  echo "== SWITCHED. After the next quarter hour check with:"; echo "sudo journalctl -u $SVC --since '30 min ago' --no-pager | grep -E 'SENT|FAIL|LATE'"; echo "undo: bash move_sn50.sh back $OLD"
else
  quiet; sudo systemctl disable --now $SVC || true; [ "$(systemctl is-active $SVC || true)" != active ] || { echo "STOP: this server still sends"; exit 1; }
  $SSH "$R" "sudo systemctl enable --now $SVC; sleep 3; systemctl is-active $SVC"; echo "== BACK on the old server"
fi
