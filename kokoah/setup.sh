#!/bin/bash
# One-time setup on your Mac: Python environment, the bot's API-wallet key (typed hidden), and your account address.
# The key is saved only on this Mac at ~/.kokoah_bot/agent_key with owner-only permissions.
set -euo pipefail
cd "$(dirname "$0")/.."
D="$HOME/.kokoah_bot"
mkdir -p "$D"
chmod 700 "$D"

if ! command -v python3 >/dev/null; then
  echo "python3 が見つかりません。ターミナルで xcode-select --install を実行してから、もう一度このスクリプトを実行してください。"
  exit 1
fi

if [ ! -x "$D/venv/bin/python" ]; then
  python3 -m venv "$D/venv"
fi
"$D/venv/bin/pip" install -q --upgrade pip
"$D/venv/bin/pip" install -q -r kokoah/requirements.txt
echo "○ Python環境の準備ができました"

if [ ! -s "$D/address" ]; then
  read -r -p "Hyperliquidの口座（メインウォレット）のアドレス 0x... を貼り付けてEnter: " ADDR
  if [[ ! "$ADDR" =~ ^0x[0-9a-fA-F]{40}$ ]]; then echo "× アドレスの形が違います"; exit 1; fi
  echo "$ADDR" > "$D/address"
fi
echo "○ 口座アドレス: $(cat "$D/address")"

if [ ! -s "$D/agent_key" ]; then
  echo "次に、ボット用に作ったAPIウォレットの秘密鍵を貼り付けます（画面には表示されません）。"
  read -r -s -p "APIウォレットの秘密鍵を貼り付けてEnter: " KEY
  echo
  if [[ ! "$KEY" =~ ^(0x)?[0-9a-fA-F]{64}$ ]]; then echo "× 秘密鍵の形が違います（16進64文字）"; exit 1; fi
  umask 077
  printf '%s\n' "$KEY" > "$D/agent_key"
  chmod 600 "$D/agent_key"
  unset KEY
fi
echo "○ APIウォレットの鍵を保存しました（$D/agent_key、本人だけ読める設定）"
echo "次は ./kokoah/run.sh check を実行してください。"
