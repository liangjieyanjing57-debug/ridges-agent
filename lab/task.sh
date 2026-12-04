#!/usr/bin/env bash
# What the lab job runs inside the challenge container. Edited per experiment.
set -uo pipefail
mkdir -p /out
python3 /lab/manifests.py /out/manifests.json || echo "manifests failed"
python3 /lab/record.py --out /out/rec --baseline 1 --repeat 1 --only "uBlock" "Pinterest" "Trust Wallet"
