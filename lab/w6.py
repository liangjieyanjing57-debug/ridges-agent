"""Public chain data: hotkey, coldkey, age and pay on one subnet at a few past blocks."""
import asyncio, sys, subprocess
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "bittensor==11.3.8"], check=False)
import bittensor as bt
N = int(sys.argv[1]); BACK = [float(x) for x in sys.argv[2].split(",")]
def f(x):
    try: return float(getattr(x, "tao", x) or 0)
    except Exception: return float(str(x) or 0)
async def main():
    async with bt.Client("finney") as c:
        head = await c.block()
        for d in BACK:
            b = int(head - d * 7200)
            try: mg = await (await c.at(b)).read("metagraph", netuid=N)
            except Exception as e: print("err", d, repr(e)[:200]); continue
            g = mg.get; inc = [f(x) for x in g("incentives")]; hk = g("hotkeys"); ck = g("coldkeys"); reg = g("block_at_registration")
            s = sum(inc) or 1; o = sorted(range(len(inc)), key=lambda i: -inc[i])[:14]
            print("days ago", d, "block", b, "paid", sum(x > 0 for x in inc))
            for i in o: print("   uid", i, str(hk[i])[:8], str(ck[i])[:8], "age %.1f" % ((b - f(reg[i])) / 7200), "share %.4f" % (inc[i] / s))
asyncio.run(main())
