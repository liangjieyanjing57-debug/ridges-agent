"""How many miners have actually published entries on chosen WTA subnets. Output: out/mini.json"""
import asyncio, json, os, time, traceback
import bittensor as bt

NETS = [int(x) for x in os.environ.get("NETS", "113,26,99").split(",")]


def plain(v):
    return json.loads(json.dumps(v, default=lambda o: getattr(o, "__dict__", str(o))))


async def main():
    out = {"started": time.strftime("%FT%TZ", time.gmtime()), "nets": {}}
    try:
        async with bt.Client("finney") as c:
            out["head"] = await c.block()
            for n in NETS:
                try:
                    rows = plain(await c.read("commitments", netuid=n))
                    out["nets"][n] = {"count": len(rows), "rows": rows[:400]}
                except Exception as e:  # noqa: BLE001
                    out["nets"][n] = {"err": repr(e)[:200]}
    except Exception:  # noqa: BLE001
        out["fatal"] = traceback.format_exc()[-1200:]
    os.makedirs("out", exist_ok=True)
    json.dump(out, open("out/mini.json", "w"), default=str)


asyncio.run(main())
