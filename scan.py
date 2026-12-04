"""Read every subnet's economics from the Bittensor chain: price, emission split, per-neuron incentive/emission,
registration burn. Output: out/subnets.json (raw enough to analyse elsewhere)."""
import asyncio
import json
import os
import sys
import time
import traceback
import urllib.request

import bittensor as bt

SKIP = {"axons", "weights", "bonds", "identities", "neuron_certificates", "prometheus"}


def plain(o):
    if hasattr(o, "tao") and not isinstance(o, (int, float, str)):
        try:
            return float(o.tao)
        except Exception:
            pass
    if hasattr(o, "__dict__"):
        return {k: v for k, v in vars(o).items() if not k.startswith("_") and k != "raw"}
    return str(o)


async def one(c, s, sem, names, prices):
    async with sem:
        row = {"netuid": s.netuid, "name": names.get(s.netuid), "price": prices.get(s.netuid), "tempo": s.tempo,
               "burn": float(s.burn.tao), "n": s.neuron_count, "state": str(s.state),
               "emission_enabled": s.pool_emission_enabled}
        for attempt in range(3):
            try:
                ew = await c.read("subnet_emission_weights", netuid=s.netuid)
                row["shares"] = getattr(ew, "shares", None) if ew else None
                break
            except Exception as e:
                row["shares_err"] = repr(e)[:300]
                await asyncio.sleep(2)
        try:
            row["identity"] = await c.read("subnet_identity", netuid=s.netuid)
        except Exception as e:
            row["identity_err"] = repr(e)[:300]
        for attempt in range(3):
            try:
                mg = await c.read("metagraph", netuid=s.netuid)
                row["mg"] = {k: v for k, v in (mg or {}).items() if k not in SKIP}
                row.pop("mg_err", None)
                break
            except Exception as e:
                row["mg_err"] = repr(e)[:300]
                await asyncio.sleep(3)
        print("netuid", s.netuid, "ok" if "mg" in row else row.get("mg_err"), flush=True)
        return row


async def main():
    os.makedirs("out", exist_ok=True)
    out = {"started": time.time()}
    try:
        req = urllib.request.Request("https://api.coingecko.com/api/v3/simple/price?ids=bittensor&vs_currencies=usd,jpy",
                                     headers={"User-Agent": "scan/1"})
        out["coingecko"] = json.loads(urllib.request.urlopen(req, timeout=30).read())
    except Exception as e:
        out["coingecko_err"] = repr(e)
    async with bt.Client("finney") as c:
        out["block"] = await c.block()
        prices = await c.read("alpha_prices")
        try:
            out["tao_usd_chain"] = plain(await c.read("tao_usd_price"))
        except Exception as e:
            out["tao_usd_err"] = repr(e)[:300]
        names = await c.read("subnet_names")
        subs = await c.read("subnets")
        print("subnets:", len(subs), flush=True)
        sem = asyncio.Semaphore(6)
        rows = await asyncio.gather(*[one(c, s, sem, names, prices) for s in subs if s.netuid != 0],
                                    return_exceptions=True)
        out["subnets"] = [r if isinstance(r, dict) else {"error": repr(r)} for r in rows]
    out["finished"] = time.time()
    with open("out/subnets.json", "w") as f:
        json.dump(out, f, default=plain)
    print("done", len(out["subnets"]), "subnets in %.0fs" % (out["finished"] - out["started"]))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
