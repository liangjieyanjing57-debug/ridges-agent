"""Read-only: our coldkey's alpha on the SN11 hotkey, sampled every SN11_STEP blocks over the last SN11_HOURS hours,
so each tempo's payout (a step up) and any withdrawal (a step down) can be seen. Public chain data only; no keys.
"""
import asyncio
import json
import os
import time

SN11_HK = "5GguVFuW4rzGEEyzpGELE6MTu1TcJgZDV7RWE4b4iJHz64Em"
HOURS = float(os.environ.get("SN11_HOURS", "14"))
STEP = int(os.environ.get("SN11_STEP", "30"))


def amt(x):
    try:
        return float(x.amount)
    except Exception:
        return float(x or 0)


async def main():
    import bittensor as bt
    out = {"hotkey": SN11_HK, "step_blocks": STEP, "samples": []}
    async with bt.Client("finney") as c:
        head = await c.block()
        now = time.time()
        out["head"] = head
        mg = await c.read("metagraph", netuid=11)
        hks = [str(h) for h in mg.get("hotkeys") or []]
        cks = [str(h) for h in mg.get("coldkeys") or []]
        ck = cks[hks.index(SN11_HK)] if SN11_HK in hks else None
        out["coldkey_prefix"] = ck[:6] if ck else None
        if not ck:
            out["err"] = "hotkey not in SN11 metagraph"
        else:
            start = head - int(HOURS * 3600 / 12)
            blocks = list(range(start - start % STEP, head + 1, STEP)) + [head]
            for b in blocks:
                try:
                    s = await (await c.at(b)).read("stake", coldkey_ss58=ck, hotkey_ss58=SN11_HK, netuid=11)
                    out["samples"].append({"block": b, "approx_utc": time.strftime("%Y-%m-%dT%H:%M", time.gmtime(now - (head - b) * 12)),
                                           "alpha": round(amt(s), 6)})
                except Exception as e:
                    out["samples"].append({"block": b, "err": repr(e)[:160]})
    os.makedirs("stats", exist_ok=True)
    json.dump(out, open("stats/sn11_hourly.json", "w"))


if __name__ == "__main__":
    asyncio.run(main())
