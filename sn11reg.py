"""SN11 registration cost and slots, read from chain. Output: out/sn11reg.json"""
import asyncio, json, os, time, traceback
import bittensor as bt
from bittensor._generated import storage as st

SM = st.SubtensorModule
NETUID = 11
KEYS = ("Burn", "MinBurn", "MaxBurn", "SubnetworkN", "MaxAllowedUids", "ImmunityPeriod", "Tempo",
        "NetworkRegistrationAllowed", "RegistrationsThisInterval", "TargetRegistrationsPerInterval",
        "AdjustmentInterval", "LastAdjustmentBlock", "BurnRegistrationsThisInterval", "MaxRegistrationsPerBlock")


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


async def read(v, name):
    if not hasattr(SM, name):
        return "missing"
    try:
        return num(await v.query(getattr(SM, name), [NETUID]))
    except Exception as e:  # noqa: BLE001
        return repr(e)[:160]


async def main():
    out = {"started": time.strftime("%FT%TZ", time.gmtime())}
    out["names"] = [n for n in dir(SM) if any(k in n for k in ("Burn", "Registration", "Immunity", "Recycle"))]
    try:
        async with bt.Client("archive") as c:
            head = await c.block()
            out["head"] = head
            v = await c.at(head)
            out["now"] = {k: await read(v, k) for k in KEYS}
            try:
                out["now"]["alpha_price"] = await v.read("alpha_price", netuid=NETUID)
            except Exception as e:  # noqa: BLE001
                out["now"]["alpha_price"] = repr(e)[:160]
            hist = {}
            for d in range(1, 8):
                b = head - 7200 * d
                try:
                    hv = await c.at(b)
                    hist[str(b)] = {k: await read(hv, k) for k in ("Burn", "SubnetworkN")}
                except Exception as e:  # noqa: BLE001
                    hist[str(b)] = repr(e)[:160]
            out["daily"] = hist
    except Exception:  # noqa: BLE001
        out["fatal"] = traceback.format_exc()[-1500:]
    os.makedirs("out", exist_ok=True)
    json.dump(out, open("out/sn11reg.json", "w"), default=str)


asyncio.run(main())
