"""Public Hyperliquid data for the busiest Kokoah miners (addresses are on Kokoah's public leaderboard). Run in CI.
Saves fills (last 3 days), portfolio (PnL / account value history), fee tier and current state per address."""
import json
import os
import time
import urllib.request

HL = "https://api.hyperliquid.xyz/info"
os.makedirs("peers", exist_ok=True)


def post(body):
    req = urllib.request.Request(HL, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    for i in range(4):
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.loads(r.read().decode())
        except Exception as e:
            print("retry", body.get("type"), repr(e)[:120])
            time.sleep(2 + 3 * i)
    return None


lb = json.loads(urllib.request.urlopen(urllib.request.Request("https://api.kokoah.com/subnet/leaderboard",
                                                              headers={"User-Agent": "Mozilla/5.0"}), timeout=40).read())
json.dump(lb, open("peers/leaderboard.json", "w"))
rows = sorted(lb, key=lambda r: -(r.get("total_volume_usd") or 0))
addrs = []
for r in rows:
    a = r.get("address")
    if a and a not in addrs and (r.get("total_volume_usd") or 0) > 100_000:
        addrs.append(a)
addrs = addrs[:14]
start = int((time.time() - 3 * 86400) * 1000)
out = {}
for a in addrs:
    rec = {}
    fills, t = [], start
    for _ in range(30):
        page = post({"type": "userFillsByTime", "user": a, "startTime": t, "aggregateByTime": False}) or []
        if not page:
            break
        fills.extend(page)
        last = max(f["time"] for f in page)
        if len(page) < 2000 or last <= t:
            break
        t = last + 1
    seen, uniq = set(), []
    for f in fills:
        k = (f.get("tid"), f.get("oid"), f.get("time"))
        if k not in seen:
            seen.add(k)
            uniq.append(f)
    rec["fills"] = uniq
    rec["portfolio"] = post({"type": "portfolio", "user": a})
    rec["fees"] = post({"type": "userFees", "user": a})
    rec["state"] = post({"type": "clearinghouseState", "user": a})
    rec["ledger"] = post({"type": "userNonFundingLedgerUpdates", "user": a, "startTime": start})
    rec["funding"] = post({"type": "userFunding", "user": a, "startTime": start})
    out[a] = rec
    print(a[:8], "fills", len(uniq))
    time.sleep(0.5)
json.dump(out, open("peers/peers.json", "w"))
