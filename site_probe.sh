#!/usr/bin/env bash
# Read-only look at the CliqueAI website: which public data endpoints its own page calls.
set -u
mkdir -p out/site && cd out/site
curl -sL --max-time 30 https://cliqueai.toptensor.ai/ -o index.html
grep -oE '(src|href)="[^"]+"' index.html | sed 's/^[a-z]*="//; s/"$//' | sort -u > assets.txt
: > endpoints.txt
while read -r a; do
  case "$a" in http*) u="$a";; /*) u="https://cliqueai.toptensor.ai$a";; *) u="https://cliqueai.toptensor.ai/$a";; esac
  case "$u" in *.js) curl -sL --max-time 30 "$u" -o b.js && grep -oE '"(https?://[^"]{4,120}|/api/[^"]{1,80})"' b.js | sort -u >> endpoints.txt;; esac
done < assets.txt
sort -u endpoints.txt -o endpoints.txt
wc -c index.html; cat assets.txt | head -20; echo "--- endpoints"; head -60 endpoints.txt
