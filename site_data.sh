#!/usr/bin/env bash
# Read-only: the public statistics the official CliqueAI site shows.
set -u
mkdir -p out/site && cd out/site
curl -sL --max-time 60 -H 'Accept: application/json' https://data.toptensor.ai/miner/statistics/overview -o overview.json
echo "overview bytes: $(wc -c < overview.json)"; head -c 1500 overview.json; echo
python3 - <<'PY'
import json, subprocess
try:
    d = json.load(open("overview.json"))
except Exception as e:
    print("not json", e); raise SystemExit
items = d.get("data") if isinstance(d, dict) else d
if isinstance(items, dict):
    items = items.get("miners") or items.get("items") or list(items.values())
ids = []
if isinstance(items, list):
    for x in items[:400]:
        if isinstance(x, dict):
            ids.append(x.get("uid", x.get("hotkey")))
print("items:", len(items) if isinstance(items, list) else type(items).__name__, "first ids:", ids[:10])
for i in [x for x in ids if x is not None][:3] + [0, 100, 200]:
    subprocess.run(["curl", "-sL", "--max-time", "60", "-H", "Accept: application/json",
                    f"https://data.toptensor.ai/miner/statistics/{i}", "-o", f"detail_{i}.json"])
PY
for f in detail_*.json; do echo "== $f $(wc -c < $f) bytes"; head -c 1200 "$f"; echo; done
