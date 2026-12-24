#!/bin/bash
# Macでの準備（1回だけ）: bash ~/Downloads/carbon_mac/setup.sh
# ~/carbon116 の中だけに入れます。ほかのアプリや設定は変えません。お金は動きません。
set -uo pipefail
UP="$(cd "$(dirname "$0")" && pwd)"; D="$HOME/carbon116"; REV=f07d0dd1fa354ed1c7517092af6a3fdfcb5634ab; UVV=0.12.7; UVSUM=127ebdda7ad953cdf198e964b570ea5771b85467ea93eb7cb6d6f8e6f55408f3
step(){ echo; echo "== $*"; }
stop(){ echo; echo "止めました: $*"; echo "ここまでの出力を全部貼ってください。"; exit 1; }
sum(){ shasum -a 256 "$1" | cut -d' ' -f1; }
get(){ curl -fL --retry 4 --retry-delay 3 --connect-timeout 20 --progress-bar -o "$2" "$1"; }
[ "$(uname -s)" = Darwin ] || stop "これはMac用です（サーバーの画面で実行していませんか？）"
[ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] || stop "M1以降のMacではありません"
[ "$(id -u)" != 0 ] || stop "sudo を付けずに実行してください"
step "1/5 空き容量"; F=$(df -g "$HOME" | tail -1 | awk '{print $4}'); echo "空き ${F}GB"; [ "$F" -ge 3 ] || stop "空きが3GB未満です"
mkdir -p "$D" && chmod 700 "$D" || stop "$D を作れません"
step "2/5 道具（uv と Python 3.11）"
if [ ! -x "$D/uv" ]; then
  get "https://github.com/astral-sh/uv/releases/download/$UVV/uv-aarch64-apple-darwin.tar.gz" "$D/uv.tgz" || stop "uv を取れません"
  [ "$(sum "$D/uv.tgz")" = "$UVSUM" ] || stop "uv のファイルが正しくありません"
  tar xzf "$D/uv.tgz" -C "$D" --strip-components=1 uv-aarch64-apple-darwin/uv || stop "uv を開けません"
fi
export UV_PYTHON_INSTALL_DIR="$D/python" UV_NO_CONFIG=1 UV_CACHE_DIR="$D/cache"
"$D/uv" --version || stop "uv が動きません"
[ -x "$D/venv/bin/python" ] || "$D/uv" venv -q --no-project --managed-python --python cpython-3.11.16-macos-aarch64-none "$D/venv" || stop "Python 3.11 が入りません"
"$D/venv/bin/python" -V || stop "Python が動きません"
step "3/5 部品（34個）"
"$D/uv" pip install -q --python "$D/venv/bin/python" --require-hashes --only-binary :all: -r "$UP/requirements-mac.txt" || stop "部品が入りません"
"$D/venv/bin/python" -c "import bittensor,numpy;print('bittensor',bittensor.__version__,'numpy',numpy.__version__)" || stop "部品が動きません"
step "4/5 Carbonの公式プログラム（約160MB）"
if ! "$D/venv/bin/python" -I "$UP/verify.py" "$D/code" "$UP/code.sha256" >/dev/null 2>&1; then
  get "https://codeload.github.com/carbonphysicsai/Carbon/tar.gz/$REV" "$D/code.tgz" || stop "公式プログラムを取れません"
  [ -e "$D/code" ] && mv "$D/code" "$D/code.old-$(date +%m%d%H%M%S)"
  mkdir "$D/code" && tar xzf "$D/code.tgz" -C "$D/code" --strip-components=1 "Carbon-$REV/carbon" "Carbon-$REV/carbon_miner_signer" "Carbon-$REV/scripts" "Carbon-$REV/kits" "Carbon-$REV/pyproject.toml" || stop "公式プログラムを開けません"
fi
"$D/venv/bin/python" -I "$UP/verify.py" "$D/code" "$UP/code.sha256" || stop "公式プログラムの中身が、確かめた版と違います"
step "5/5 モデルと鍵の確認"
"$D/venv/bin/python" -I "$UP/verify.py" "$UP/recipes" "$UP/recipes.sha256" || stop "モデルのファイルが壊れています"
[ -e "$D/recipes" ] && mv "$D/recipes" "$D/recipes.old-$(date +%m%d%H%M%S)"
cp -R "$UP/recipes" "$D/recipes" && cp "$UP/run.py" "$UP/carbon" "$UP/address" "$UP/targets.json" "$D/" || stop "コピーできません"
"$D/venv/bin/python" -B "$D/run.py" key || stop "鍵の確認で止まりました"
rm -rf "$D/code.tgz" "$D/uv.tgz" "$D/cache"; echo; echo "準備できました。次は: bash ~/carbon116/carbon terms"
