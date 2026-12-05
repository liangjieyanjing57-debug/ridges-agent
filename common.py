import asyncio
import random

from bittensor._generated import storage as st

SM = st.SubtensorModule
REG_START = 6573966      # NetworkRegistrationStartBlock (pruning era)
DEPLOY = 8334450         # TaoInRefundDeploymentBlock (runtime 415)
LOG = []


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


async def retry(fn, what="", tries=8):
    for i in range(tries):
        try:
            return await fn()
        except Exception as e:  # noqa: BLE001
            m = repr(e).lower()
            if i == tries - 1:
                LOG.append({"what": what, "error": repr(e)[:240]})
                return None
            slow = ("rate" in m or "budget" in m or "policy" in m or "429" in m)
            await asyncio.sleep((30 + 30 * i if slow else 3 * (i + 1)) + random.random() * 3)


async def q(c, item, params, block, what=""):
    async def f():
        v = await c.at(block)
        return num(await v.query(item, params))
    return await retry(f, what or f"{item} {params} {block}")


async def qb(c, item, keys, block, what=""):
    async def f():
        return [num(x) for x in await c.query_batch(item, [[k] for k in keys], block=block)]
    return await retry(f, what or f"batch {item} {block}")


async def pool(c, n, block):
    """price inputs for subnet n at block"""
    async def f():
        v = await c.at(block)
        t, a = await asyncio.gather(v.query(SM.SubnetTAO, [n]), v.query(SM.SubnetAlphaIn, [n]))
        return {"T": num(t), "A": num(a)}
    return await retry(f, f"pool {n} {block}")


async def full(c, n, block):
    async def f():
        v = await c.at(block)
        items = {"T": SM.SubnetTAO, "A": SM.SubnetAlphaIn, "O": SM.SubnetAlphaOut, "Pr": SM.SubnetProtocolAlpha,
                 "S": SM.TotalAlphaStaked, "mp": SM.SubnetMovingPrice, "reg": SM.NetworkRegisteredAt,
                 "added": SM.NetworksAdded}
        res = await asyncio.gather(*[v.query(i, [n]) for i in items.values()], return_exceptions=True)
        return {k: (None if isinstance(r, Exception) else num(r)) for k, r in zip(items, res)}
    return await retry(f, f"full {n} {block}")


async def find_predecessor(c, n, reg):
    """If netuid n was reused at `reg`, return (dissolve_block X, predecessor reg, predecessor first-emission)."""
    async def alive(b):
        v = await c.at(b)
        a, r = await asyncio.gather(v.query(SM.NetworksAdded, [n]), v.query(SM.NetworkRegisteredAt, [n]))
        a, r = num(a), num(r)
        return bool(a) and r not in (None, 0, reg), r
    lo = None
    for back in (3000, 20000, 60000):
        res = await retry(lambda: alive(reg - back), f"alive {n} {reg-back}")
        if res and res[0]:
            lo, preg = reg - back, res[1]
            break
        if res is None:
            return None
    if lo is None:
        return None
    hi = reg
    while hi - lo > 1:
        mid = (lo + hi) // 2
        res = await retry(lambda: alive(mid), f"alive {n} {mid}")
        if res is None:
            return None
        if res[0]:
            lo = mid
        else:
            hi = mid
    pfe = await q(c, SM.FirstEmissionBlockNumber, [n], lo, f"pfe {n}")
    return hi, preg, pfe
