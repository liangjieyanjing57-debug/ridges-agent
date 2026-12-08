#!/bin/bash
# ./kokoah/run.sh check            ... 準備の確認だけ（注文は出さない）
# ./kokoah/run.sh start [COIN]     ... 1日の試験運転を開始（既定はBTC）。止めるときは Ctrl+C（注文取消と手仕舞いまで自動）
set -euo pipefail
cd "$(dirname "$0")/.."
D="$HOME/.kokoah_bot"
PY="$D/venv/bin/python"
ADDR="$(cat "$D/address")"
CMD="${1:-check}"
COIN="${2:-BTC}"
case "$CMD" in
  check)
    exec "$PY" -m kokoah.live check --address "$ADDR" --coin "$COIN"
    ;;
  start)
    # caffeinate keeps the Mac awake while the bot runs
    exec caffeinate -dimsu "$PY" -m kokoah.live run --address "$ADDR" --coin "$COIN" \
      --order-usd 40 --max-pos-usd 200 --leverage 5 --hours 24 \
      --stop-cost-pct 0.06 --min-volume 10000 --max-loss-usd 15
    ;;
  *)
    echo "使い方: ./kokoah/run.sh check | start [COIN]"; exit 1 ;;
esac
