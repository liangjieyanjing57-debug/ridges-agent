#!/usr/bin/env bash
# Rehearsal of synth/move_sn50.sh: the "old server" is a container with the programs installed the way they are on the real one (without the
# services of SN11), the "new server" is the job's own machine. A stand-in answers instead of the validator, so nothing is sent anywhere.
set -euo pipefail
RAW=https://raw.githubusercontent.com/liangjieyanjing57-debug/ridges-agent; OLDF=2f48cbf74b25e7331e45fb7b99444b72e29d1c9a
echo "== old server"; docker run -d --name old ubuntu:24.04 sleep infinity >/dev/null; IP=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' old)
docker exec old bash -c "apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq openssh-server rsync sudo curl git openssl ca-certificates >/dev/null; id ubuntu || useradd -m -s /bin/bash ubuntu; echo 'ubuntu ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/u; mkdir -p /run/sshd /home/ubuntu/.ssh; chown -R ubuntu:ubuntu /home/ubuntu; chmod 700 /home/ubuntu/.ssh; echo active > /tmp/svc; chmod 666 /tmp/svc"
docker exec -i old bash -c "cat > /usr/bin/systemctl; chmod 755 /usr/bin/systemctl" <<'SYS'
#!/bin/bash
# stand-in: remembers whether the service runs
echo "$(date -u +%H:%M:%S) $*" >> /tmp/svc.log; chmod 666 /tmp/svc.log 2>/dev/null || true
case "$*" in *disable*) echo inactive > /tmp/svc;; *enable*) echo active > /tmp/svc;; *is-active*) cat /tmp/svc; [ "$(cat /tmp/svc)" = active ];; esac
SYS
docker exec old /usr/sbin/sshd
for f in synth/deploy_nf3.sh synth/deploy_nf31.sh; do docker cp $f old:/home/ubuntu/$(basename $f); done
docker exec -e NFKEY="$NFKEY" -u ubuntu -w /home/ubuntu old bash -c "set -e; export HOME=/home/ubuntu NF3_REHEARSAL=1 PATH=/home/ubuntu/.local/bin:\$PATH; curl -LsSf https://astral.sh/uv/install.sh | sh 2>&1 | tail -1; git clone -q https://github.com/synthdataco/synth-subnet synth-subnet; cd synth-subnet; git checkout -q 769abfd; uv sync -q 2>&1 | tail -3; uv pip install -q --python .venv/bin/python pyarrow; curl -fsSL $RAW/fa037d0/synth/modeling.py -o synth/miner/modeling.py; curl -fsSL $RAW/$OLDF/synth/ivsig.py -o synth/miner/ivsig.py; curl -fsSL $RAW/$OLDF/synth/iv_hist_seed.json -o synth/miner/iv_hist_seed.json; mkdir -p /tmp/n2; curl -fsSL $RAW/227fc00cdfac35ad684d59518b14f10190bd42cb/nf2.tar.gz | tar xz -C /tmp/n2; ls /tmp/n2 | head; cp -r /tmp/n2/nf synth/miner/; cp /tmp/n2/live_sim.py synth/miner/; cp /tmp/n2/push_miner.py .; cd; bash deploy_nf3.sh 2>&1 | tail -4; bash deploy_nf31.sh 2>&1 | tail -4; cd synth-subnet; .venv/bin/python -c \"
from bittensor_wallet import Wallet
w=Wallet(name='miner',hotkey='synth'); w.create_new_coldkey(use_password=False,overwrite=True,n_words=12,suppress=True); w.create_new_hotkey(use_password=False,overwrite=True,n_words=12,suppress=True)\" >/dev/null 2>&1; ls ~/.bittensor/wallets/miner ~/.bittensor/wallets/miner/hotkeys; ls -a ~ | tr '\n' ' '"
echo "== stand-in for the validator"; cat > /tmp/fake.py <<'PY'
import http.server, json, time
class H(http.server.BaseHTTPRequestHandler):
    def r(s, c, d): b = json.dumps(d).encode(); s.send_response(c); s.send_header("Content-Length", str(len(b))); s.end_headers(); s.wfile.write(b)
    def do_GET(s): s.r(200, {"server_time_ms": time.time() * 1000, "status": "ok"})
    def do_POST(s): n = int(s.headers["Content-Length"]); s.rfile.read(n); open("/tmp/got.log", "a").write(f"{time.strftime('%H:%M:%S')} {s.headers['X-Synth-Competition']} {s.headers['X-Synth-Start-Time']} {n}\n"); s.r(202, {"receipt": {"format_validation": "CORRECT"}, "verdict": {"credit_eligible": True, "codes": []}})
    def log_message(s, *a): pass
http.server.ThreadingHTTPServer(("127.0.0.1", 9999), H).serve_forever()
PY
nohup python3 /tmp/fake.py >/dev/null 2>&1 & sleep 1; export SN50_ENDPOINT=http://127.0.0.1:9999
echo "== prepare"; sudo --preserve-env=SN50_ENDPOINT bash synth/move_sn50.sh prepare "$IP" | tee /tmp/prep.txt | tail -8; LINE=$(grep -m1 "^echo 'ssh-ed25519" /tmp/prep.txt); docker exec -u ubuntu -e HOME=/home/ubuntu old bash -c "$LINE"
echo "== copy"; time sudo -u ubuntu -H --preserve-env=SN50_ENDPOINT bash /home/ubuntu/move_sn50.sh copy "$IP" 2>&1 | sed -E 's/typical move at the end [0-9.]+%/typical move ok/'
echo "== wallet on the new machine"; sudo ls -la /home/ubuntu/.bittensor/wallets/miner /home/ubuntu/.bittensor/wallets/miner/hotkeys | awk '{print $1,$9}'
echo "== switch"; sudo -u ubuntu -H --preserve-env=SN50_ENDPOINT bash /home/ubuntu/move_sn50.sh switch "$IP"; echo "old server: $(docker exec old cat /tmp/svc)"; M=$(( $(date +%s) / 60 % 15 )); W=$(( (17 - M) * 60 )); echo "waiting $W s for the next quarter hour"; sleep $W; echo "received by the stand-in:"; cat /tmp/got.log || true; sudo journalctl -u synth-push --no-pager | grep -E "SENT|FAIL|LATE|Error" | cut -c1-200 | tail -20; free -m | head -2; ps -o rss= -p "$(systemctl show -p MainPID --value synth-push)" | awk '{print "memory of the service", int($1/1024), "MB"}'
echo "== back"; sudo -u ubuntu -H bash /home/ubuntu/move_sn50.sh back "$IP"; echo "here: $(systemctl is-active synth-push || true), old server: $(docker exec old cat /tmp/svc)"; docker exec old cat /tmp/svc.log | tail -12; echo done
