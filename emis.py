"""Actual alpha emission per block for every subnet (halvings), plus per-UID Emission for candidates. Output: out/emis.json"""
import asyncio, json, os, time, traceback
import bittensor as bt
from bittensor._generated import storage as st

SM = st.SubtensorModule
CAND = [4, 11, 19, 36, 42, 51, 53, 56, 61, 64, 107, 110, 118, 124, 128]


def num(x):
    if x is None or isinstance(x, (int, float, str)):
        return x
    for a in ("rao", "value"):
        if hasattr(x, a):
            try:
                return int(getattr(x, a))
            except Exception:
                pass
    if isinstance(x, dict) and "bits" in x:
        return x["bits"] / 2**32
    if isinstance(x, (list, tuple)):
        return [num(y) for y in x]
    try:
        return int(x)
    except Exception:
        return str(x)


async def snap(c, block, nets):
    v = await c.at(block)
    items = {"aoe": SM.SubnetAlphaOutEmission, "aie": SM.SubnetAlphaInEmission, "tie": SM.SubnetTaoInEmission,
             "A": SM.SubnetAlphaIn, "O": SM.SubnetAlphaOut, "T": SM.SubnetTAO, "tempo": SM.Tempo,
             "ew": SM.SubnetEmissionWeights}
    res = {}
    for k, it in items.items():
        try:
            vals = await c.query_batch(it, [[n] for n in nets], block=block)
            res[k] = {n: num(x) for n, x in zip(nets, vals)}
        except Exception as e:  # noqa: BLE001
            res[k] = {"err": repr(e)[:200]}
    return res


async def main():
    out = {"started": time.strftime("%FT%TZ", time.gmtime())}
    try:
        async with bt.Client("finney") as c:
            head = await c.block()
            out["head"] = head
            subs = await c.read("subnets")
            nets = sorted(s.netuid for s in subs if s.netuid != 0)
            out["now"] = await snap(c, head, nets)
            out["day_ago"] = await snap(c, head - 7200, nets)
            v = await c.at(head)
            em = {}
            for n in CAND:
                try:
                    em[n] = num(await v.query(SM.Emission, [n]))
                except Exception as e:  # noqa: BLE001
                    em[n] = repr(e)[:200]
            out["uid_emission"] = em
            try:
                out["block_emission"] = num(await v.query(SM.BlockEmission, []))
            except Exception as e:  # noqa: BLE001
                out["block_emission"] = repr(e)[:200]
    except Exception:  # noqa: BLE001
        out["fatal"] = traceback.format_exc()[-1500:]
    os.makedirs("out", exist_ok=True)
    json.dump(out, open("out/emis.json", "w"), default=str)


asyncio.run(main())
