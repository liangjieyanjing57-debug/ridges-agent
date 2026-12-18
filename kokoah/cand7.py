"""SN50: recently registered miners — do they get queried (incentive > 0), and how long did it take?"""
import asyncio, ipaddress

def f(x):
    try:
        return float(getattr(x, "tao", x) or 0)
    except Exception:
        try:
            return float(str(x))
        except Exception:
            return 0.0

def ipstr(ax):
    ip = ax.get("ip") if isinstance(ax, dict) else getattr(ax, "ip", None)
    try:
        s = str(ipaddress.ip_address(int(ip)))
        return ".".join(s.split(".")[:2]) + ".x.x"
    except Exception:
        return str(ip)

async def snap(c, block=None):
    kw = {"netuid": 50}
    if block:
        kw["block"] = block
    m = await c.read("metagraph", **kw)
    g = m.get
    return {k: (g(k) or []) for k in ("hotkeys", "coldkeys", "block_at_registration", "emission", "incentives", "axons", "validator_permit")} | {"block": f(g("block"))}

async def main():
    import bittensor as bt
    async with bt.Client("finney") as c:
        prices = await c.read("alpha_prices")
        pr = await c.read("tao_usd_price"); usd = pr.get("feed_usd") or pr.get("accepted_usd") or 0
        px = f(prices.get(50)); per_day = 7200 / 361
        now = await snap(c)
        B = now["block"]
        young = [i for i in range(len(now["hotkeys"])) if (B - f(now["block_at_registration"][i])) / 7200 < 12 and not now["validator_permit"][i]]
        print("SN50 now block", B, "young(<12d) miners", len(young), "usd", usd)
        hist = {}
        for hours in (6, 12, 24, 48, 72, 120):
            try:
                hist[hours] = await asyncio.wait_for(snap(c, int(B - hours * 300)), 90)
            except Exception as e:
                print("SN50 hist fail", hours, repr(e)[:120])
        for i in sorted(young, key=lambda i: f(now["block_at_registration"][i])):
            age = (B - f(now["block_at_registration"][i])) / 7200
            usd_day = f(now["emission"][i]) / 1e9 * per_day * px * usd
            hk = str(now["hotkeys"][i])
            trail = []
            for hours, s in sorted(hist.items()):
                same = i < len(s["hotkeys"]) and str(s["hotkeys"][i]) == hk
                trail.append(f"{hours}h:{'-' if not same else round(f(s['emission'][i]) / 1e9 * per_day * px * usd, 1)}")
            print(f"SN50 YOUNG uid {i} hk {hk[:6]} ck {str(now['coldkeys'][i])[:6]} age_d {age:.2f} usd_day {usd_day:.1f} ip {ipstr(now['axons'][i])} | ago: {' '.join(trail)}")

asyncio.run(main())
