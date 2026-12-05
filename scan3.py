"""Per-UID miner earnings for every subnet: who earns how much, how new the earners are. Output: out/scan3.json"""
import asyncio, json, os, time, traceback
import bittensor as bt

SEM = asyncio.Semaphore(6)


def fl(x):
    try:
        return float(x)
    except Exception:
        try:
            return float(getattr(x, "tao"))
        except Exception:
            return 0.0


async def one(v, n, out):
    async with SEM:
        try:
            mg = await v.read("metagraph", netuid=n)
            hk = mg.get("hotkeys") or []
            out[n] = {
                "inc": [fl(x) for x in (mg.get("incentives") or [])],
                "ck": mg.get("coldkeys") or [],
                "reg": [int(x) for x in (mg.get("block_at_registration") or [])],
                "lu": [int(x) for x in (mg.get("last_update") or [])],
                "vp": [bool(x) for x in (mg.get("validator_permit") or [])],
                "ip": [str((a.get("ip") if isinstance(a, dict) else getattr(a, "ip", "")) or "") for a in (mg.get("axons") or [])],
                "imm": mg.get("immunity_period"), "burn": fl(mg.get("burn")), "owner_ck": str(mg.get("owner_coldkey")),
                "tao_in": fl(mg.get("tao_in")), "alpha_in": fl(mg.get("alpha_in")), "n": len(hk),
            }
        except Exception as e:  # noqa: BLE001
            out[n] = {"err": repr(e)[:200]}


async def main():
    out = {"started": time.strftime("%FT%TZ", time.gmtime())}
    try:
        async with bt.Client("finney") as c:
            head = await c.block()
            out["head"] = head
            v = await c.at(head)
            subs = await c.read("subnets")
            nets = sorted(s.netuid for s in subs if s.netuid != 0)
            res = {}
            await asyncio.gather(*[one(v, n, res) for n in nets])
            out["subnets"] = res
    except Exception:  # noqa: BLE001
        out["fatal"] = traceback.format_exc()[-1500:]
    os.makedirs("out", exist_ok=True)
    json.dump(out, open("out/scan3.json", "w"), default=str)


asyncio.run(main())
