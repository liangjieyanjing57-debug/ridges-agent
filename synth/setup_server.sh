#!/usr/bin/env bash
# SN50 Synth miner on this host, with our model. Run as the normal user (ubuntu), not root:
#   bash setup_server.sh <hotkey name>
# Installs into ~/synth-subnet, runs as systemd service synth-miner (low CPU priority, so SN11 is not disturbed).
set -euo pipefail
HK="${1:?hotkey name, e.g. synth}"
W="$HOME/.bittensor/wallets/miner"
[ -f "$W/hotkeys/$HK" ] || { echo "STOP: $W/hotkeys/$HK not found (copy the hotkey file first)"; exit 1; }
[ -f "$W/coldkeypub.txt" ] || { echo "STOP: $W/coldkeypub.txt not found (copy coldkeypub.txt first)"; exit 1; }
[ -f "$W/coldkey" ] && { echo "STOP: a coldkey file is on this server. Delete it: rm $W/coldkey"; exit 1; }
command -v uv >/dev/null || { curl -LsSf https://astral.sh/uv/install.sh | sh; }
export PATH="$HOME/.local/bin:$PATH"
cd "$HOME"
[ -d synth-subnet ] || git clone -q https://github.com/synthdataco/synth-subnet synth-subnet
cd synth-subnet && git fetch -q && git checkout -q 769abfd
uv sync -q
RAW=https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent/main/synth
curl -fsSL $RAW/modeling.py -o synth/miner/modeling.py
curl -fsSL $RAW/live_sim.py -o synth/miner/live_sim.py
grep -q "OUR_MODEL_OVERRIDE" synth/miner/simulations.py || cat >> synth/miner/simulations.py <<'PY'

# OUR_MODEL_OVERRIDE: use our model; fall back to the stock simulation if anything fails.
_stock_generate_simulations = generate_simulations


def generate_simulations(asset="BTC", start_time: str = "", time_increment=300, time_length=86400, num_simulations=1):
    try:
        from synth.miner.live_sim import generate_simulations as _ours
        return _ours(asset=asset, start_time=start_time, time_increment=time_increment,
                     time_length=time_length, num_simulations=num_simulations)
    except Exception as e:  # never miss a prompt
        bt.logging.error(f"our model failed for {asset}: {e!r}; using stock simulation")
        return _stock_generate_simulations(asset=asset, start_time=start_time, time_increment=time_increment,
                                           time_length=time_length, num_simulations=num_simulations)
PY
grep -q "^import bittensor as bt" synth/miner/simulations.py || sed -i '1i import bittensor as bt' synth/miner/simulations.py
# self-test: one 24h and one 1h prediction through the same function the miner calls
PYTHONPATH=. .venv/bin/python - <<'PY'
import time, numpy as np, datetime as dt
from synth.miner.simulations import generate_simulations
from synth.miner import live_sim
for a in ("BTC","ETH","SOL","XRP","HYPE","XAU","NVDAX","TSLAX","AAPLX","GOOGLX","SP500","SPCX","WTIOIL"):
    t = time.time(); s = live_sim.closes(a, int(live_sim.model.CONTEXT_DAYS)); print(f"CACHE {a}: {len(s)} minutes up to {s.index[-1] if len(s) else None} in {time.time()-t:.1f}s")
st = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=1)).replace(second=0, microsecond=0).isoformat()
for a, ti, tl in (("BTC", 300, 86400), ("HYPE", 60, 3600), ("SP500", 300, 86400)):
    t = time.time(); out = generate_simulations(asset=a, start_time=st, time_increment=ti, time_length=tl, num_simulations=1000)
    paths = np.asarray(out[2:], dtype=float)
    print(f"SELFTEST {a} {tl}s: {paths.shape} first={paths[0,0]:.4g} in {time.time()-t:.1f}s")
PY
sudo tee /etc/systemd/system/synth-miner.service >/dev/null <<UNIT
[Unit]
Description=SN50 Synth miner ($HK)
After=network-online.target
[Service]
User=$USER
WorkingDirectory=$HOME/synth-subnet
Environment=PYTHONPATH=.
ExecStart=$HOME/synth-subnet/.venv/bin/python neurons/miner.py --netuid 50 --wallet.name miner --wallet.hotkey $HK --axon.port 8091 --blacklist.validator_min_stake 65000 --logging.info
Nice=19
CPUWeight=10
Restart=always
RestartSec=15
[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now synth-miner
sleep 20
systemctl is-active synth-miner
sudo journalctl -u synth-miner --no-pager | tail -15
