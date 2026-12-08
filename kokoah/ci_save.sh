#!/usr/bin/env bash
# Used by the kokoah-paper workflow. Usage: ci_save.sh SRC DEST [RUNCOPY]
# Puts SRC on the kokoah-paper-data branch as DEST (and as runs/RUNCOPY if given), retrying if another job pushed first.
set -u
src="$1"; dest="$2"; runcopy="${3:-}"
test -n "$src" && test -f "$src" || exit 0
work="$(mktemp -d)"
cp "$src" "$work/payload.json"
cd "$work"
git init -q store && cd store
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git remote add origin "https://x-access-token:${TOKEN}@github.com/${GITHUB_REPOSITORY}"
for i in 1 2 3 4 5 6; do
  if git ls-remote --exit-code --heads origin kokoah-paper-data >/dev/null 2>&1; then
    git fetch -q origin kokoah-paper-data && git checkout -q -f -B kokoah-paper-data FETCH_HEAD
  else
    git checkout -q --orphan kokoah-paper-data
  fi
  mkdir -p runs "$(dirname "$dest")"
  cp ../payload.json "$dest"
  if [ -n "$runcopy" ]; then cp ../payload.json "runs/$runcopy"; fi
  git add -A
  git commit -q -m "kokoah paper $dest" || exit 0
  if git push -q origin kokoah-paper-data; then exit 0; fi
  sleep $((RANDOM % 20 + 5))
done
exit 1
