#!/usr/bin/env bash
# Hone（Bittensor SN5）のマイナーを、新しい Ubuntu 24.04 サーバーに設定して起動する。
#
# 使い方（サーバーに ssh で入って、通常ユーザーのまま）:
#   bash setup_miner.sh <ホットキー名> [モデル] [ポート]
#   例: bash setup_miner.sh hone1
#   （SN11 のサーバーでも動く。SN11 を邪魔しないよう CPU と入出力の優先度を下げて動かす）
#
# 事前に Mac からサーバーへ、この2つだけをコピーしておく（coldkey 本体は絶対に送らない）:
#   ~/.bittensor/wallets/miner/coldkeypub.txt
#   ~/.bittensor/wallets/miner/hotkeys/<ホットキー名>
#
# 何をするか: 必要なソフトを入れる → 公式コードを固定版で取得 → 設定ファイル(.env)を作る
# （OpenRouter のキーはここで貼り付け、画面に出さない）→ 8091番ポートを開ける →
# 自動で再起動するサービスとして登録 → 登録済みなら起動。
# お金が動くのは、起動後にマイナーが OpenRouter を呼ぶ分だけ（キーの上限が効く）。
set -euo pipefail

HOTKEY="${1:-}"
MODEL="${2:-openai/gpt-6-luna-pro}"   # 2026-12-14 の試験で 3/3 合格、1問 $0.015〜0.024
PORT="${3:-8101}"
WALLET=miner
COMMIT=5cb091f0acd94ffc1655ad7a7b4eebc4894c69b7   # hone-test で試験した版
DIR="$HOME/hone-subnet"
W="$HOME/.bittensor/wallets/$WALLET"

say() { printf '\n== %s\n' "$*"; }
stop() { printf '\n中止: %s\n' "$*" >&2; exit 1; }

[ -n "$HOTKEY" ] || stop "使い方: bash setup_miner.sh <ホットキー名> [モデル]"
[ "$(id -u)" != 0 ] || stop "root ではなく通常ユーザー（例: ubuntu）で実行してください"
[ ! -e "$W/coldkey" ] || stop "このサーバーに coldkey があります。すぐ削除してください（coldkey は Mac だけに置く）"
[ -f "$W/coldkeypub.txt" ] || stop "$W/coldkeypub.txt がありません（Mac からコピー）"
[ -f "$W/hotkeys/$HOTKEY" ] || stop "$W/hotkeys/$HOTKEY がありません（Mac からコピー）"
chmod 700 "$W" "$W/hotkeys"
chmod 600 "$W/hotkeys/$HOTKEY"
. /etc/os-release
echo "OS: ${PRETTY_NAME:-不明} / CPU: $(nproc) / メモリ: $(free -g | awk '/Mem:/{print $2" GB（空き "$7" GB）"}') / 負荷: $(cut -d' ' -f1-3 /proc/loadavg)"
FREE_HOME=$(df -BG --output=avail "$HOME" | tail -1 | tr -dc 0-9)
FREE_TMP=$(df -BG --output=avail /tmp | tail -1 | tr -dc 0-9)
FREE_GB=$(( FREE_HOME < FREE_TMP ? FREE_HOME : FREE_TMP ))
echo "空きディスク: ホーム ${FREE_HOME} GB / 一時置き場(/tmp) ${FREE_TMP} GB"
[ "${FREE_GB:-0}" -ge 40 ] || stop "空きディスクが 40GB 未満です（1課題で最大 12GB 使うことがある）。中止します"
if ss -ltn | awk '{print $4}' | grep -q ":${PORT}\$"; then
  ss -ltnp 2>/dev/null | grep ":${PORT} " || true
  stop "ポート ${PORT} は使用中です。空いている番号を3番目に指定してください（例: bash setup_miner.sh $HOTKEY $MODEL 8111）"
fi
echo "使うポート: ${PORT}（空いています）"

say "必要なソフトを入れる"
sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git python3.12-venv >/dev/null || command -v python3.12 >/dev/null || stop "python3.12 を入れられませんでした"

say "公式コードを取得（固定版 ${COMMIT:0:7}）"
[ -d "$DIR/.git" ] || git clone -q https://github.com/hone-subnet-org/hone-subnet.git "$DIR"
git -C "$DIR" fetch -q origin
git -C "$DIR" checkout -q -f "$COMMIT"
[ -x "$DIR/.venv/bin/python" ] || python3.12 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install -q --upgrade pip
"$DIR/.venv/bin/pip" install -q -e "${DIR}[chain,miner]"

say "モデルへの要求から対数確率の指定を外す（検証者は不要。OpenRouter の一部の提供元で失敗の元になる）"
f="$DIR/rlvr/neurons/demo_miner.py"
sed -i '/^            "logprobs": True,$/d; /^            "top_logprobs": 5,$/d' "$f"
if grep -q '"top_logprobs": 5,' "$f"; then stop "書き換えに失敗しました"; fi

if [ -f "$DIR/.env" ]; then
  say "設定ファイル .env は既にあるので、そのまま使う"
else
  say "設定ファイル .env を作る"
  read -rsp "OpenRouter のマイナー用キーを貼り付けて Enter（画面には出ません）: " KEY
  echo
  [ -n "$KEY" ] || stop "キーが空です"
  ( umask 077
    cat > "$DIR/.env" <<EOF
NETUID=5
SUBTENSOR_NETWORK=finney
WALLET_NAME=$WALLET
WALLET_HOTKEY=$HOTKEY
BEDROCK_API_KEY=$KEY
BEDROCK_BASE_URL=https://openrouter.ai/api/v1
BEDROCK_MODEL=$MODEL
BEDROCK_MAX_TOKENS=16384
BEDROCK_TEMPERATURE=1.0
BEDROCK_REASONING_EFFORT=high
BEDROCK_REQUEST_TIMEOUT_S=540
BEDROCK_MAX_RETRIES=2
BEDROCK_UPLOAD_RESERVE_S=20
AXON_HOST=0.0.0.0
AXON_PORT=$PORT
AXON_EXTERNAL_IP=
MINER_MAX_CONCURRENT_REQUESTS=3
MINER_MAX_WORKSPACE_TOOL_CALLS=48
MINER_MAX_REQUEST_BYTES=1000000
MINER_METAGRAPH_SYNC_S=300
MINER_MIN_STAKE=0
MINER_REQUIRE_VALIDATOR_PERMIT=true
EOF
  )
  unset KEY
fi

if command -v ufw >/dev/null && sudo ufw status | grep -q "Status: active"; then
  say "ファイアウォールで ${PORT} 番を開ける"
  sudo ufw allow ${PORT}/tcp >/dev/null
fi

say "自動で再起動するサービスとして登録"
sudo tee /etc/systemd/system/hone-miner.service >/dev/null <<EOF
[Unit]
Description=Hone SN5 demo miner ($HOTKEY)
After=network-online.target
Wants=network-online.target

[Service]
User=$USER
WorkingDirectory=$DIR
ExecStart=/bin/bash $DIR/start_demo_miner.sh
Restart=always
RestartSec=30
# SN11 の仕事を優先させる（このマイナーはほぼ AI の返事待ち）
Nice=10
CPUQuota=200%
IOSchedulingClass=idle

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable -q hone-miner

say "SN5 への登録を確認"
registered=$("$DIR/.venv/bin/python" - "$WALLET" "$HOTKEY" <<'PY'
import sys
import bittensor as bt
wallet = bt.Wallet(name=sys.argv[1], hotkey=sys.argv[2])
subtensor = bt.Subtensor(network="finney")
print("yes" if subtensor.is_hotkey_registered(netuid=5, hotkey_ss58=wallet.hotkey.ss58_address) else "no",
      wallet.hotkey.ss58_address)
PY
)
echo "$registered"
if [ "${registered%% *}" != "yes" ]; then
  echo "まだ SN5 に登録されていないので、ここでは起動しません（準備は完了）。Mac で登録した後に: sudo systemctl start hone-miner"
  exit 0
fi

say "起動"
sudo systemctl restart hone-miner
sleep 40
sudo journalctl -u hone-miner -n 25 --no-pager
echo
echo "「[demo-miner] serving netuid=5 ...」が出ていれば起動成功。ログを見続けるには: sudo journalctl -u hone-miner -f"
