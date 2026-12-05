"""True spot alpha price (runtime API, balancer weights) for every subnet, now and over 14 days. Output: out/emis.json"""
import asyncio, json, os, time, traceback
import urllib.request
import bittensor as bt
from bittensor._generated import storage as st

SW = st.Swap
SM = st.SubtensorModule


def num(x):
    for a in ("rao", "value"):
        if hasattr(x, a):
            try:
                return int(getattr(x, a))
            except Exception:
                pass
    try:
        return json.loads(json.dumps(x, default=lambda o: getattr(o, "__dict__", str(o))))
    except Exception:
        return str(x)


async def main():
    out = {"started": time.strftime("%FT%TZ", time.gmtime()), "prices": {}}
    try:
        with urllib.request.urlopen("https://api.coingecko.com/api/v3/simple/price?ids=bittensor&vs_currencies=jpy,usd", timeout=20) as r:
            out["tao_price"] = json.loads(r.read().decode())
    except Exception as e:  # noqa: BLE001
        out["tao_price"] = repr(e)[:200]
    try:
        async with bt.Client("archive") as c:
            head = await c.block()
            out["head"] = head
            for d in (0, 1, 2, 3, 7, 14):
                b = head - d * 7200
                try:
                    v = await c.at(b)
                    out["prices"][b] = await v.read("alpha_prices")
                except Exception as e:  # noqa: BLE001
                    out["prices"][b] = repr(e)[:200]
            v = await c.at(head)
            subs = await c.read("subnets")
            nets = sorted(s.netuid for s in subs if s.netuid != 0)
            res = {}
            for k, it in {"bal": SW.SwapBalancer, "trv": SW.BalancerTaoReservoir, "arv": SW.BalancerAlphaReservoir,
                          "T": SM.SubnetTAO, "A": SM.SubnetAlphaIn}.items():
                try:
                    vals = await c.query_batch(it, [[n] for n in nets], block=head)
                    res[k] = {n: num(x) for n, x in zip(nets, vals)}
                except Exception as e:  # noqa: BLE001
                    res[k] = {"err": repr(e)[:200]}
            out["pool"] = res
    except Exception:  # noqa: BLE001
        out["fatal"] = traceback.format_exc()[-1500:]
    os.makedirs("out", exist_ok=True)
    json.dump(out, open("out/emis.json", "w"), default=str)


asyncio.run(main())
