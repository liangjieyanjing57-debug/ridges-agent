"""All-subnet spot prices at several past blocks (control for market-wide moves). Output: out/price_ctrl.json"""
import asyncio, json, os, time, traceback
import bittensor as bt

DAYS = [30, 21, 16, 14, 13, 12, 11, 10, 7, 3, 0]


async def main():
    out = {"started": time.strftime("%FT%TZ", time.gmtime())}
    try:
        async with bt.Client("archive") as c:
            head = await c.block()
            out["head"] = head
            res = {}
            for d in DAYS:
                b = int(head - d * 7200)
                for i in range(6):
                    try:
                        v = await c.at(b)
                        p = await v.read("alpha_prices")
                        res[d] = {"block": b, "prices": {str(k): float(getattr(x, "tao", x)) for k, x in p.items()}}
                        try:
                            res[d]["tao_usd"] = str(await v.read("tao_usd_price"))[:300]
                        except Exception as e:  # noqa: BLE001
                            res[d]["tao_usd"] = "ERR " + repr(e)[:100]
                        break
                    except Exception as e:  # noqa: BLE001
                        res[d] = {"err": repr(e)[:200]}
                        await asyncio.sleep(30)
                print(d, "ok" if "prices" in res[d] else res[d], flush=True)
            out["prices"] = res
    except Exception:  # noqa: BLE001
        out["fatal"] = traceback.format_exc()[-1200:]
    os.makedirs("out", exist_ok=True)
    json.dump(out, open("out/price_ctrl.json", "w"), default=str)


asyncio.run(main())
