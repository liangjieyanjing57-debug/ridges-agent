#!/usr/bin/env bash
# Switch our SN50 miner to the current SN50 rules (push to https://synth.arbos.life, BX scoring).
# Run as the normal user (ubuntu), in ~/synth-subnet already set up by setup_server.sh:
#   bash push_setup.sh synth
# Stops the old axon miner (SN50 no longer queries axons), self-tests one real signed send, then runs the
# push miner as systemd service synth-push (low CPU priority, so SN11 is not disturbed).
set -euo pipefail
HK="${1:-synth}"
W="$HOME/.bittensor/wallets/miner"
[ -f "$W/hotkeys/$HK" ] || { echo "STOP: $W/hotkeys/$HK not found"; exit 1; }
[ -f "$W/coldkey" ] && { echo "STOP: a coldkey file is on this server. Delete it: rm $W/coldkey"; exit 1; }
cd "$HOME/synth-subnet"
RAW=https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent/main/synth
curl -fsSL "$RAW/push_miner.py" -o push_miner.py
curl -fsSL "$RAW/modeling.py" -o synth/miner/modeling.py
curl -fsSL "$RAW/live_sim.py" -o synth/miner/live_sim.py
sudo systemctl disable --now synth-miner 2>/dev/null || true
echo "== self-test (one real 1h BTC send, about 1-2 minutes)"
PYTHONPATH=. .venv/bin/python -u push_miner.py --hotkey "$HK" --selftest
sudo tee /etc/systemd/system/synth-push.service >/dev/null <<UNIT
[Unit]
Description=SN50 push miner ($HK)
After=network-online.target
[Service]
User=$USER
WorkingDirectory=$HOME/synth-subnet
Environment=PYTHONPATH=.
ExecStart=$HOME/synth-subnet/.venv/bin/python -u push_miner.py --hotkey $HK
Nice=19
CPUWeight=10
Restart=always
RestartSec=10
[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now synth-push
sleep 5
systemctl is-active synth-push
echo "== next credit rounds are at :00 :15 :30 :45 (1h) and :00-:04 (24h); check sends with:"
echo "sudo journalctl -u synth-push --since '30 min ago' --no-pager | grep -E 'SENT|FAIL|LATE'"
