"""Who earns the miner pool on chosen new subnets right now, and what a miner UID costs. Output: out/mini.json"""
import asyncio, json, os, time, traceback
import bittensor as bt
from common import SM, num

NETS = [int(x) for x in os.environ.get("NETS", "113,26,99,116,131,35,84").split(",")]


async def main():
    out = {"started": time.strftime("%FT%TZ", time.gmtime()), "nets": {}}
    try:
        async with bt.Client("finney") as c:
            head = await c.block()
            out["head"] = head
            v = await c.at(head)
            for n in NETS:
                r = {}
                try:
                    mg = await v.read("metagraph", netuid=n)
                    inc = [float(x) for x in (mg.get("incentives") or mg.get("incentive") or [])]
                    hk, ck = mg.get("hotkeys") or [], mg.get("coldkeys") or []
                    top = sorted(range(len(inc)), key=lambda i: -inc[i])[:5]
                    r["n_uids"] = len(hk)
                    r["top"] = [{"uid": i, "incentive": inc[i], "hotkey": hk[i], "coldkey": ck[i]} for i in top]
                    r["n_earning"] = sum(1 for x in inc if x > 0)
                    r["owner_hotkey"] = str(mg.get("owner_hotkey"))
                    r["owner_coldkey"] = str(mg.get("owner_coldkey"))
                    r["keys"] = sorted(k for k in mg.keys())[:80]
                except Exception as e:  # noqa: BLE001
                    r["mg_err"] = repr(e)[:200]
                for k, item in (("burn", SM.Burn), ("immunity", SM.ImmunityPeriod), ("max_uids", SM.MaxAllowedUids),
                                ("reg_allowed", SM.NetworkRegistrationAllowed), ("tempo", SM.Tempo)):
                    try:
                        r[k] = num(await v.query(item, [n]))
                    except Exception as e:  # noqa: BLE001
                        r[k] = "ERR " + repr(e)[:80]
                out["nets"][n] = r
    except Exception:  # noqa: BLE001
        out["fatal"] = traceback.format_exc()[-1200:]
    os.makedirs("out", exist_ok=True)
    json.dump(out, open("out/mini.json", "w"), default=str)


asyncio.run(main())
