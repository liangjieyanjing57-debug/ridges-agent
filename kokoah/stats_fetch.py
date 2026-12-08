"""Fetch Kokoah's public subnet stats plus TAO and SN39 alpha prices (run in CI; no keys)."""
import json
import os
import urllib.request

UA = {"User-Agent": "Mozilla/5.0 (kokoah-stats)", "Accept": "application/json"}
os.makedirs("stats", exist_ok=True)


def get(url, name, data=None):
    try:
        req = urllib.request.Request(url, headers=dict(UA, **({"Content-Type": "application/json"} if data else {})),
                                     data=json.dumps(data).encode() if data else None)
        with urllib.request.urlopen(req, timeout=40) as r:
            b = r.read()
        open(f"stats/{name}", "wb").write(b)
        print("OK", url, len(b))
        return b
    except Exception as e:
        print("ERR", url, repr(e)[:200])
        return None


base = "https://api.kokoah.com"
for p in ["/subnet", "/subnet/leaderboard", "/subnet/stats", "/subnet/history", "/subnet/days", "/subnet/pool",
          "/subnet/config", "/subnet/rules", "/miners", "/v1/subnet", "/v1/subnet/leaderboard", "/v1/public-config"]:
    get(base + p, "kokoah" + p.replace("/", "_") + ".json")
get("https://api.coingecko.com/api/v3/simple/price?ids=bittensor,hyperliquid&vs_currencies=usd,jpy", "coingecko.json")
get("https://provider.trajrl.com/onboard/trajrl_provider.py", "trajrl_provider.py.txt")  # SN11 onboarding script, read only
get("https://api.hyperliquid.xyz/info", "hl_meta_ctxs.json", {"type": "metaAndAssetCtxs"})


async def chain():
    import bittensor as bt
    async with bt.Client("finney") as c:
        block = await c.block()
        prices = await c.read("alpha_prices")
        p = prices.get(39)
        p = float(getattr(p, "tao", p)) if p is not None else None
        try:
            tao_usd = await c.read("tao_usd_price")
            tao_usd = float(getattr(tao_usd, "tao", tao_usd))
        except Exception as e:
            tao_usd = repr(e)[:200]
        return {"block": block, "sn39_tao_per_alpha": p, "tao_usd_chain": tao_usd}


try:
    import asyncio
    out = asyncio.run(chain())
    json.dump(out, open("stats/sn39_chain.json", "w"), default=str)
    print("OK chain", out)
except Exception as e:
    print("ERR chain", repr(e)[:300])
