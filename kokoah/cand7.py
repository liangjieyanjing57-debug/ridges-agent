"""SN50: raw axon entries for top earners vs ours; how many miners publish an IP; earners without IP."""
import asyncio, ipaddress
def f(x):
    try: return float(getattr(x, "tao", x) or 0)
    except Exception:
        try: return float(str(x))
        except Exception: return 0.0
async def main():
    import bittensor as bt
    async with bt.Client("finney") as c:
        m = await c.read("metagraph", netuid=50); g = m.get
        ax, em, vp = g("axons") or [], g("emission") or [], g("validator_permit") or []
        for i in (18, 118, 113, 132, 33, 1, 0, 5):
            print("SN50 RAW", i, ax[i] if i < len(ax) else None, "em", em[i] if i < len(em) else None)
        served = [i for i in range(len(ax)) if isinstance(ax[i], dict) and ax[i].get("ip") not in (0, "0", None)]
        earners = sorted(range(len(em)), key=lambda i: -f(em[i]))[:25]
        print("SN50 served_count", len(served), "of", len(ax))
        print("SN50 top25 earners served?", [(i, i in served) for i in earners])
        try:
            ai = await c.read("axon_info", netuid=50, uid=118); print("SN50 axon_info 118", ai)
        except Exception as e:
            print("SN50 axon_info err", repr(e)[:150])
asyncio.run(main())
