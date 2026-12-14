#!/usr/bin/env bash
# Hone（Bittensor SN5）のマイナーを、同じサーバーにもう1枠足す。
# 先に setup_miner.sh で1枠目（hone1）を作ってあることが前提。プログラム・設定(.env)・OpenRouter のキーは1枠目と共用する。
#
# 使い方（サーバーに ssh で入って、通常ユーザーのまま）:
#   bash add_miner.sh <ホットキー名> <ポート>
#   例: bash add_miner.sh hone2 8102
#
# 事前に Mac からサーバーへ、このファイルだけをコピーしておく（coldkey 本体は絶対に送らない）:
#   ~/.bittensor/wallets/miner/hotkeys/<ホットキー名>
#
# 何をするか: 空きディスクとポートを確かめる → この枠用の起動ファイルとサービス（hone-miner-<ホットキー名>）を作る
# → SN5 に登録済みなら起動して、ログを表示する。お金はここでは動かない。
set -euo pipefail

HOTKEY="${1:-}"
PORT="${2:-}"
WALLET=miner
DIR="$HOME/hone-subnet"
W="$HOME/.bittensor/wallets/$WALLET"
UNIT="hone-miner-$HOTKEY"

say() { printf '\n== %s\n' "$*"; }
stop() { printf '\n中止: %s\n' "$*" >&2; exit 1; }

[ -n "$HOTKEY" ] && [ -n "$PORT" ] || stop "使い方: bash add_miner.sh <ホットキー名> <ポート>（例: bash add_miner.sh hone2 8102）"
[[ "$HOTKEY" =~ ^[A-Za-z0-9_-]+$ ]] || stop "ホットキー名は英数字・-・_ だけにしてください"
[[ "$PORT" =~ ^[0-9]+$ ]] || stop "ポートは数字で指定してください"
[ "$(id -u)" != 0 ] || stop "root ではなく通常ユーザー（例: ubuntu）で実行してください"
[ ! -e "$W/coldkey" ] || stop "このサーバーに coldkey があります。すぐ削除してください（coldkey は Mac だけに置く）"
[ -f "$W/coldkeypub.txt" ] || stop "$W/coldkeypub.txt がありません（Mac からコピー）"
[ -f "$W/hotkeys/$HOTKEY" ] || stop "$W/hotkeys/$HOTKEY がありません（Mac からコピー）"
[ -f "$DIR/.env" ] && [ -x "$DIR/.venv/bin/python" ] || stop "1枠目の準備（setup_miner.sh）が終わっていません"
[ "$HOTKEY" != "$(sed -n 's/^WALLET_HOTKEY=//p' "$DIR/.env")" ] || stop "$HOTKEY は1枠目（hone-miner）で既に使っています"
chmod 600 "$W/hotkeys/$HOTKEY"

# いま動いているマイナーの数（この枠を足した後の数で、空きディスクを見積もる）
RUNNING=$(systemctl list-units --type=service --state=running --no-legend 'hone-miner*' | wc -l)
NEED=$(( (RUNNING + 1) * 30 ))   # 1枠あたり同時3課題 × 最大10GB
FREE_HOME=$(df -BG --output=avail "$HOME" | tail -1 | tr -dc 0-9)
FREE_TMP=$(df -BG --output=avail /tmp | tail -1 | tr -dc 0-9)
FREE_GB=$(( FREE_HOME < FREE_TMP ? FREE_HOME : FREE_TMP ))
echo "動いているマイナー: ${RUNNING} 枠 / 空きディスク: ホーム ${FREE_HOME} GB・/tmp ${FREE_TMP} GB（目安 ${NEED} GB 以上）"
[ "${FREE_GB:-0}" -ge "$NEED" ] || stop "空きディスクが目安の ${NEED} GB に足りません"
if ss -ltn | awk '{print $4}' | grep -q ":${PORT}\$"; then
  ss -ltnp 2>/dev/null | grep ":${PORT} " || true
  stop "ポート ${PORT} は使用中です。別の番号にしてください（例: bash add_miner.sh $HOTKEY $((PORT + 1))）"
fi
echo "使うポート: ${PORT}（空いています）"

say "この枠用の起動ファイルを作る（設定は1枠目と同じ。ホットキーとポートだけ差し替える）"
cat > "$DIR/run_extra.sh" <<'EOF'
#!/usr/bin/env bash
# 使い方: run_extra.sh <ホットキー名> <ポート>  （add_miner.sh が作るサービスから呼ばれる）
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
source .venv/bin/activate
export PYTHONPATH="$PWD:${PYTHONPATH:-}"
set -a; source .env; set +a
export WALLET_HOTKEY="$1" AXON_PORT="$2"   # 環境変数は .env より優先される
echo "[run_extra] netuid=${NETUID} wallet=${WALLET_NAME}/${WALLET_HOTKEY} port=${AXON_PORT}"
exec python -u scripts/run_demo_miner.py
EOF
chmod 700 "$DIR/run_extra.sh"

if command -v ufw >/dev/null && sudo ufw status | grep -q "Status: active"; then
  say "ファイアウォールで ${PORT} 番を開ける"
  sudo ufw allow "${PORT}/tcp" >/dev/null
fi

say "自動で再起動するサービス ${UNIT} として登録"
sudo tee "/etc/systemd/system/${UNIT}.service" >/dev/null <<EOF
[Unit]
Description=Hone SN5 demo miner ($HOTKEY)
After=network-online.target
Wants=network-online.target

[Service]
User=$USER
WorkingDirectory=$DIR
ExecStart=/bin/bash $DIR/run_extra.sh $HOTKEY $PORT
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
sudo systemctl enable -q "$UNIT"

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
  echo "まだ SN5 に登録されていないので、ここでは起動しません（準備は完了）。Mac で登録した後に: sudo systemctl start ${UNIT}"
  exit 0
fi

say "起動"
sudo systemctl restart "$UNIT"
sleep 40
sudo journalctl -u "$UNIT" -n 25 --no-pager
echo
echo "「[demo-miner] serving netuid=5 ... port=${PORT}」が出ていれば起動成功。ログを見続けるには: sudo journalctl -u ${UNIT} -f"
