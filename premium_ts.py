"""Liquidation premium over time for the subnets nearest to pruning, plus subnet-limit history.
Output: out/premium_ts.json"""
import asyncio
import json
import os
import time
import traceback

import bittensor as bt
from bittensor._generated import storage as st

SM = st.SubtensorModule
NETS = [int(x) for x in os.environ.get("NETS", "49,40,98,55,72,123,20,106,86,16,103,125,27,45,119").split(",")]
DAYS = [float(x) for x in os.environ.get("DAYS", "60,45,30,21,14,10,7,3,1,0").split(",")]
LIMIT_DAYS = [float(x) for x in os.environ.get("LIMIT_DAYS", "40,30,25,20,17,15,13,11,9,7,5,3,0").split(",")]


def num(x):
    if x is None:
        return None
    if isinstance(x, bool):
        return int(x)
    if isinstance(x, (int, float)):
        return x
    for a in ("rao", "value"):
        if hasattr(x, a):
            try:
                return int(getattr(x, a))
            except Exception:
                pass
    if isinstance(x, dict) and "bits" in x:
        return x["bits"] / 2**32
    try:
        return int(x)
    except Exception:
        return str(x)


async def retry(fn, tries=7):
    for i in range(tries):
        try:
            return await fn()
        except Exception as e:  # noqa: BLE001
            m = repr(e).lower()
            if i == tries - 1:
                return {"err": repr(e)[:200]}
            await asyncio.sleep(45 if ("rate" in m or "budget" in m or "policy" in m) else 4 * (i + 1))


async def snap(v, n):
    keys = ["tao_in", "alpha_in", "staked", "protocol_alpha", "moving_price", "registered_at", "alpha_out", "added"]
    items = [SM.SubnetTAO, SM.SubnetAlphaIn, SM.TotalAlphaStaked, SM.SubnetProtocolAlpha, SM.SubnetMovingPrice,
             SM.NetworkRegisteredAt, SM.SubnetAlphaOut, SM.NetworksAdded]
    res = await asyncio.gather(*[v.query(i, [n]) for i in items])
    return {k: num(r) for k, r in zip(keys, res)}


async def main():
    out = {"started": time.strftime("%FT%TZ", time.gmtime()), "nets": NETS}
    try:
        async with bt.Client("archive") as c:
            head = await c.block()
            out["head"] = head
            limits = {}
            for d in LIMIT_DAYS:
                b = int(head - d * 7200)
                async def lim():
                    v = await c.at(b)
                    a, cnt = await asyncio.gather(v.query(SM.SubnetLimit), v.query(SM.TotalNetworks))
                    return {"limit": num(a), "total_networks": num(cnt)}
                limits[d] = await retry(lim)
                print("limit", d, limits[d], flush=True)
            out["limits"] = limits
            series = {}
            for n in NETS:
                series[n] = {}
                for d in DAYS:
                    b = int(head - d * 7200)
                    async def one():
                        v = await c.at(b)
                        return await snap(v, n)
                    series[n][d] = await retry(one)
                print("net", n, "done", flush=True)
            out["series"] = series
    except Exception:  # noqa: BLE001
        out["fatal"] = traceback.format_exc()[-1500:]
    out["finished"] = time.strftime("%FT%TZ", time.gmtime())
    os.makedirs("out", exist_ok=True)
    json.dump(out, open("out/premium_ts.json", "w"), default=str)


asyncio.run(main())
