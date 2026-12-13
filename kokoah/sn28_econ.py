"""Read-only SN28 (gm / SayGM) economics: for every paid miner hotkey, compare its on-chain emission
with the served value the public gm registry reports for it. Public data only; no keys.
Output: stats/sn28_econ.json and "SN28ECON" lines on stdout.
"""
import asyncio
import json
import os
import urllib.request

NETUID = 28
REG = "https://registry.saygm.com"


def f(x):
    try:
        return float(getattr(x, "tao", x) or 0)
    except Exception:
        try:
            return float(str(x))
        except Exception:
            return 0.0


def get(url):
    try:
        r = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        with urllib.request.urlopen(r, timeout=30) as resp:
            return json.load(resp)
    except Exception as e:
        return {"_error": repr(e)[:200]}


async def main():
    import bittensor as bt
    try:
        usd = float(json.load(open("stats/coingecko.json"))["bittensor"]["usd"])
    except Exception:
        usd = 0.0
    async with bt.Client("finney") as c:
        block = await c.block()
        prices = await c.read("alpha_prices")
        p = f(prices.get(NETUID))
        mg = await c.read("metagraph", netuid=NETUID)
    hks = [str(h) for h in mg.get("hotkeys") or []]
    cks = [str(h) for h in mg.get("coldkeys") or []]
    em = [f(x) / 1e9 for x in mg.get("emission") or []]
    tempo = int(f(mg.get("tempo") or 360)) or 360
    owner = str(mg.get("owner_hotkey") or "")
    per_day = 7200 / (tempo + 1)
    rows = []
    for i, h in enumerate(hks):
        if em[i] <= 0:
            continue
        e_usd = em[i] * per_day * p * usd
        ern = get(f"{REG}/miners/{h}/earnings?limit=10")
        eps = ern.get("epochs") or [] if isinstance(ern, dict) else []
        served = [int(x.get("earnings_ndollars") or 0) / 1e9 for x in eps]
        reqs = [int(x.get("successful_requests") or 0) for x in eps]
        fins = [x.get("finalized_at") for x in eps]
        rows.append({"uid": i, "hk": h, "ck": cks[i][:8], "owner": h == owner, "emission_usd_day": round(e_usd, 2),
                     "served_usd_epochs": [round(s, 2) for s in served], "requests": reqs, "finalized": fins[:3],
                     "total_served_usd": round(int((ern.get("total_earnings_ndollars") or 0)) / 1e9, 2) if isinstance(ern, dict) and ern.get("total_earnings_ndollars") else None,
                     "err": ern.get("_error") if isinstance(ern, dict) else None})
    rows.sort(key=lambda r: -r["emission_usd_day"])
    products = get(f"{REG}/products")
    sources = get(f"{REG}/miners/products/sources")
    caps = get(f"{REG}/capabilities")
    out = {"block": block, "alpha_price_tao": p, "tao_usd": usd, "tempo": tempo, "rows": rows,
           "products": products, "sources": sources, "capabilities": caps}
    os.makedirs("stats", exist_ok=True)
    with open("stats/sn28_econ.json", "w") as fh:
        json.dump(out, fh)
    for r in rows[:60]:
        print("SN28ECON", json.dumps(r))
    print("SN28PROD", json.dumps(products)[:3000])
    print("SN28SRC", json.dumps(sources)[:2000])


if __name__ == "__main__":
    asyncio.run(main())
