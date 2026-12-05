"""Daily alpha price (tao_in/alpha_in) for candidate subnets over 30 days, plus SDK price. Output: out/emis.json"""
import asyncio, json, os, time, traceback
import bittensor as bt
from bittensor._generated import storage as st

SM = st.SubtensorModule
CAND = [19, 36, 51, 64, 4, 56, 124, 11]


def num(x):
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


async def main():
    out = {"started": time.strftime("%FT%TZ", time.gmtime()), "series": {}}
    try:
        async with bt.Client("archive") as c:
            head = await c.block()
            out["head"] = head
            for d in range(0, 31):
                b = head - d * 7200
                v = await c.at(b)
                row = {}
                for n in CAND:
                    try:
                        t, a, mp = await asyncio.gather(v.query(SM.SubnetTAO, [n]), v.query(SM.SubnetAlphaIn, [n]),
                                                        v.query(SM.SubnetMovingPrice, [n]))
                        row[n] = [num(t), num(a), num(mp)]
                    except Exception as e:  # noqa: BLE001
                        row[n] = repr(e)[:120]
                out["series"][b] = row
            try:
                v = await c.at(head)
                out["sdk_subnet19"] = json.loads(json.dumps(await v.read("subnet", netuid=19), default=lambda o: getattr(o, "__dict__", str(o))))
            except Exception as e:  # noqa: BLE001
                out["sdk_subnet19"] = repr(e)[:300]
    except Exception:  # noqa: BLE001
        out["fatal"] = traceback.format_exc()[-1500:]
    os.makedirs("out", exist_ok=True)
    json.dump(out, open("out/emis.json", "w"), default=str)


asyncio.run(main())
