#!/usr/bin/env bash
# kitani（Bittensor SN132）の open 枠マイナーを、Vast.ai で借りた RTX PRO 6000 1枚の中に作って起動する。
# モデルは qwen/qwen4-35b-a3b（空き枠が一番多い。公式の vLLM Qwen4 イメージと公式設定をそのまま使う）。
#
# 使い方（Vast のインスタンスに root で ssh して）:
#   bash setup_vast.sh <ホットキー名> [同時に受ける数]
#   例: bash setup_vast.sh kitani1
#
# 事前に Mac からこのインスタンスへ、この2つだけをコピーしておく（coldkey 本体は絶対に送らない）:
#   /root/.bittensor/wallets/miner/coldkeypub.txt
#   /root/.bittensor/wallets/miner/hotkeys/<ホットキー名>
# そして Mac で、このホットキーを SN132 に登録しておく（ハードウェア登録には登録済みのホットキーが要る）。
#
# 何をするか:
#   確認（GPU・空きディスク・鍵）→ kitani-miner を別の箱(venv)に入れる → 公式設定を取得
#   → 再起動しても自動で上がる起動ファイル(run_all.sh)を作る → vLLM とマイナーを起動
#   → モデルの読み込み完了を待つ → kitani の確認用ログイン(kitani-check)を作る
#   → ハードウェア（GPU）をホットキーの署名で登録 → 状態を表示。
# お金は動かない（GPU 代は Vast がインスタンスの稼働時間で引く）。
set -euo pipefail

HOTKEY="${1:-}"
CONC="${2:-8}"   # RTX PRO 6000 は 8 本で 2 単位（kitani の公開名簿で proven 8 / ceiling 2）
WALLET=miner
MINER_COMMIT=558344fdb795e79a45c423cbb154136063177302      # kitani の README が指定する版（0.2.5）
MODEL_ID=qwen/qwen4-35b-a3b
CONFIG=qwen4-35b-a3b.yaml
BASE=/root/kitani
VENV=/opt/kitani
W=/root/.bittensor/wallets/$WALLET

say() { printf '\n== %s\n' "$*"; }
stop() { printf '\n中止: %s\n' "$*" >&2; exit 1; }
penv() { tr '\0' '\n' < /proc/1/environ 2>/dev/null | sed -n "s/^$1=//p" | head -1; }

[ -n "$HOTKEY" ] || stop "使い方: bash setup_vast.sh <ホットキー名> [同時に受ける数]"
[[ "$HOTKEY" =~ ^[A-Za-z0-9_-]+$ ]] || stop "ホットキー名は英数字・-・_ だけにしてください"
[[ "$CONC" =~ ^[0-9]+$ ]] || stop "同時に受ける数は数字で指定してください"
[ "$(id -u)" = 0 ] || stop "root で実行してください（Vast のインスタンスは root で入ります）"
[ ! -e "$W/coldkey" ] || stop "ここに coldkey があります。すぐ削除してください（coldkey は Mac だけに置く）"
[ -f "$W/coldkeypub.txt" ] || stop "$W/coldkeypub.txt がありません（Mac からコピー）"
[ -f "$W/hotkeys/$HOTKEY" ] || stop "$W/hotkeys/$HOTKEY がありません（Mac からコピー）"
chmod 700 "$W" "$W/hotkeys"; chmod 600 "$W/hotkeys/$HOTKEY"

say "GPU とディスクを確認"
command -v nvidia-smi >/dev/null || stop "nvidia-smi がありません（GPU が見えていません）"
nvidia-smi --query-gpu=index,name,uuid,memory.total --format=csv,noheader
NGPU=$(nvidia-smi -L | wc -l)
[ "$NGPU" = 1 ] || stop "GPU が ${NGPU} 枚見えています。この手順は1枚用です"
GPU_NAME=$(nvidia-smi --query-gpu=name --format=csv,noheader | head -1)
GPU_UUID=$(nvidia-smi --query-gpu=uuid --format=csv,noheader | head -1)
echo "$GPU_NAME" | grep -qi "PRO 6000" || stop "GPU が RTX PRO 6000 ではありません（$GPU_NAME）"
FREE_GB=$(df -BG --output=avail /root | tail -1 | tr -dc 0-9)
echo "空きディスク: ${FREE_GB} GB（モデルの重みで約 40〜60 GB 使う）"
[ "${FREE_GB:-0}" -ge 100 ] || stop "空きディスクが 100 GB 未満です。ディスクを大きくして借り直してください"
command -v vllm >/dev/null || stop "vllm コマンドがありません。イメージが vllm/vllm-openai:qwen4 になっているか確認してください"
python3 -c 'import sys; assert sys.version_info >= (3, 12), sys.version' || stop "Python 3.12 以上が必要です"

PUBLIC_IP="${PUBLIC_IPADDR:-$(penv PUBLIC_IPADDR)}"
SSH_PORT="${VAST_TCP_PORT_22:-$(penv VAST_TCP_PORT_22)}"
[ -n "$PUBLIC_IP" ] && [ -n "$SSH_PORT" ] || stop "公開 IP か SSH の外向きポートが分かりません（直接接続 --direct で借りたか確認）"
echo "公開 IP: $PUBLIC_IP / 外から見た SSH ポート: $SSH_PORT"

say "必要なソフトを入れる"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq git curl python3-venv openssh-server >/dev/null

say "kitani-miner を別の箱(venv)に入れる（vLLM の環境は触らない）"
[ -x "$VENV/bin/python" ] || python3 -m venv --system-site-packages "$VENV"
"$VENV/bin/pip" install -q "kitani-miner[gpu-work] @ git+https://github.com/kitani-inc/kitani-subnet-miner.git@${MINER_COMMIT}"
"$VENV/bin/kitani-miner" --version

say "公式の vLLM 設定を取得（中身は変えない）"
mkdir -p "$BASE/logs"
[ -d "$BASE/src/.git" ] || git clone -q https://github.com/kitani-inc/kitani-subnet-miner.git "$BASE/src"
git -C "$BASE/src" fetch -q origin
git -C "$BASE/src" checkout -q -f "$MINER_COMMIT"
[ -f "$BASE/src/configs/$CONFIG" ] || stop "設定ファイル $CONFIG が見つかりません"

say "自動起動ファイルを作る（インスタンスが再起動しても vLLM とマイナーが上がる）"
cat > "$BASE/run_all.sh" <<EOF
#!/usr/bin/env bash
# vLLM とマイナーを、落ちたら自動で立ち上げ直す。Vast の on-start からも呼ばれる。
cd $BASE
pgrep -f "kitani-loop-vllm" >/dev/null || nohup bash -c 'exec -a kitani-loop-vllm bash -c "while true; do VLLM_USE_RUST_FRONTEND=1 vllm serve --config $BASE/src/configs/$CONFIG --host 127.0.0.1 --port 8000 >> $BASE/logs/vllm.log 2>&1; sleep 10; done"' >/dev/null 2>&1 &
pgrep -f "kitani-loop-miner" >/dev/null || nohup bash -c 'exec -a kitani-loop-miner bash -c "until curl -sf http://127.0.0.1:8000/v1/models >/dev/null; do sleep 15; done; while true; do $VENV/bin/kitani-miner --tier open --wallet $WALLET --hotkey $HOTKEY --upstream http://127.0.0.1:8000 --model $MODEL_ID=$CONC >> $BASE/logs/miner.log 2>&1; sleep 10; done"' >/dev/null 2>&1 &
EOF
chmod 700 "$BASE/run_all.sh"
bash "$BASE/run_all.sh"

say "モデルの読み込みを待つ（初回は重みのダウンロードで 10〜40 分かかる）"
for i in $(seq 1 240); do
  if curl -sf http://127.0.0.1:8000/v1/models >/dev/null; then echo "vLLM 起動完了"; break; fi
  if [ $((i % 8)) = 0 ]; then echo "  待機中（$((i / 4)) 分）: $(tail -1 "$BASE/logs/vllm.log" 2>/dev/null | cut -c1-150)"; fi
  sleep 15
done
curl -sf http://127.0.0.1:8000/v1/models >/dev/null || stop "60 分たっても vLLM が上がりません。ログ: tail -50 $BASE/logs/vllm.log"
curl -s http://127.0.0.1:8000/v1/models; echo

say "kitani の確認用ログイン（kitani-check）を作る"
getent group video >/dev/null || groupadd video
id kitani-check >/dev/null 2>&1 || useradd --create-home --shell /bin/sh --groups video kitani-check
install -d -m 700 -o kitani-check -g kitani-check /home/kitani-check/.ssh
INFO=$("$VENV/bin/kitani-miner-hardware" info)
echo "$INFO" | grep -v '^from=' || true
KEYLINE=$(echo "$INFO" | grep '^from=' | head -1)
[ -n "$KEYLINE" ] || stop "kitani の確認用の鍵の行が取得できませんでした"
printf '%s\n' "$KEYLINE" > /home/kitani-check/.ssh/authorized_keys
chown kitani-check:kitani-check /home/kitani-check/.ssh/authorized_keys
chmod 600 /home/kitani-check/.ssh/authorized_keys
pgrep -x sshd >/dev/null || { mkdir -p /run/sshd; /usr/sbin/sshd; }
if sshd -T 2>/dev/null | grep -qiE '^(allowusers|allowgroups) '; then
  sshd -T 2>/dev/null | grep -iE '^(allowusers|allowgroups) '
  stop "この sshd はログインできる人を制限しています。画面をそのまま貼ってください（設定の直し方を出します）"
fi
# GPU が kitani-check から見えるか（確認プログラムは root ではなくこのログインで動く）
su -s /bin/sh kitani-check -c 'nvidia-smi -L' || stop "kitani-check から GPU が見えません"

say "ハードウェア（GPU）をホットキーの署名で kitani に登録"
"$VENV/bin/kitani-miner-hardware" register --wallet "$WALLET" --hotkey "$HOTKEY" \
  --host "$PUBLIC_IP" --port "$SSH_PORT" --user kitani-check \
  --gpu "$GPU_UUID" --inference-port 8000

HK_SS58=$("$VENV/bin/python" -c "from bittensor_wallet import Wallet; print(Wallet(name='$WALLET', hotkey='$HOTKEY').hotkey.ss58_address)")
say "状態（ホットキー $HK_SS58）"
sleep 60
echo "--- マイナーのログ（最後の15行）"; tail -15 "$BASE/logs/miner.log" || true
echo "--- ハードウェア確認の結果"; curl -s "https://subnet.kitani.ai/v1/subnet/hardware/$HK_SS58"; echo
echo
echo "マイナーのログに admitted が出ていれば、kitani の審査（100件の有料リクエストと負荷試験）が始まっています。"
echo "ログを見続けるには: tail -f $BASE/logs/miner.log"
echo "このあとは ssh を閉じてください（root のログインが残っていると確認で警告が出ることがあります）。"
