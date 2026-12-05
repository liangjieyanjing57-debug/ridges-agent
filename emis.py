"""SN19 per-UID on-chain emission and incentive after the last epoch, to compare with blockmachine.io payouts. Output: out/emis.json"""
import asyncio, json, os, time, traceback
import bittensor as bt
from bittensor._generated import storage as st

SM = st.SubtensorModule


def num(x):
    for a in ("rao", "value"):
        if hasattr(x, a):
            try:
                return int(getattr(x, a))
            except Exception:
                pass
    if isinstance(x, (list, tuple)):
        return [num(y) for y in x]
    try:
        return int(x)
    except Exception:
        try:
            return float(x)
        except Exception:
            return str(x)


async def main():
    out = {"started": time.strftime("%FT%TZ", time.gmtime())}
    try:
        async with bt.Client("archive") as c:
            head = await c.block()
            out["head"] = head
            for b in (head, 9644161 + 5, 9636961 + 5):
                v = await c.at(b)
                r = {}
                for k, it in {"em": SM.Emission, "inc": SM.Incentive, "le": SM.LastMechansimStepBlock if hasattr(SM, "LastMechansimStepBlock") else SM.BlocksSinceLastStep}.items():
                    try:
                        r[k] = num(await v.query(it, [19]))
                    except Exception as e:  # noqa: BLE001
                        r[k] = repr(e)[:160]
                try:
                    r["price"] = await v.read("alpha_price", netuid=19)
                except Exception as e:  # noqa: BLE001
                    r["price"] = repr(e)[:160]
                out[str(b)] = r
    except Exception:  # noqa: BLE001
        out["fatal"] = traceback.format_exc()[-1500:]
    os.makedirs("out", exist_ok=True)
    json.dump(out, open("out/emis.json", "w"), default=str)


asyncio.run(main())
