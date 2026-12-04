"""Registration price history: read each subnet's burn (registration cost) at past blocks
from an archive node, so we can see how low it dips and how often. Output: out/burn_history.json"""
import asyncio
import json
import os
import sys
import time
import traceback
import urllib.request

import bittensor as bt

# netuid -> sampling step in blocks (360 blocks = one adjustment interval, about 72 minutes)
NETS = {61: 60, 124: 360, 50: 360, 111: 360, 118: 720}
DAYS = int(os.environ.get("DAYS", "7"))


def rao_of(value):
    rao = getattr(value, "rao", None)
    if rao is not None:
        return int(rao)
    return int(round(float(getattr(value, "tao", value)) * 1e9))


async def main():
    os.makedirs("out", exist_ok=True)
    out = {"started": time.time(), "days": DAYS, "series": {}, "errors": {}}
    try:
        req = urllib.request.Request("https://api.coingecko.com/api/v3/simple/price?ids=bittensor&vs_currencies=usd,jpy",
                                     headers={"User-Agent": "burnhist/1"})
        out["coingecko"] = json.loads(urllib.request.urlopen(req, timeout=30).read())
    except Exception as e:
        out["coingecko_err"] = repr(e)
    async with bt.Client("archive") as c:
        head = await c.block()
        out["head"] = head
        sem = asyncio.Semaphore(6)

        async def one(netuid, block):
            err = None
            async with sem:
                for attempt in range(4):
                    try:
                        snap = await c.at(block)
                        return [block, rao_of(await snap.read("burn", netuid=netuid))]
                    except Exception as e:
                        err = repr(e)[:200]
                        await asyncio.sleep(1 + attempt)
            return [block, None, err]

        for netuid, step in NETS.items():
            blocks = list(range(head - DAYS * 7200, head + 1, step))
            rows = await asyncio.gather(*[one(netuid, b) for b in blocks])
            out["series"][str(netuid)] = rows
            ok = sum(1 for r in rows if r[1] is not None)
            print("netuid", netuid, "samples", ok, "/", len(rows), flush=True)
            bad = [r for r in rows if r[1] is None]
            if bad:
                out["errors"][str(netuid)] = bad[:5]
    out["finished"] = time.time()
    with open("out/burn_history.json", "w") as f:
        json.dump(out, f)
    print("done in %.0fs" % (out["finished"] - out["started"]))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
