"""public chain data only: who is paid on one subnet right now (share of the miners' pool per account), and the pool's price"""
import asyncio,json,sys
import bittensor as bt
N=int(sys.argv[1])
def f(x):
    try: return float(getattr(x,"tao",x) or 0)
    except Exception:
        try: return float(str(x).strip("ταβγθاאبـ‎ "))
        except Exception: return 0.
async def main():
    async with bt.Client("finney") as c:
        m=await c.read("metagraph",netuid=N); g=lambda k:list(getattr(m,k,None) or (m.get(k) if isinstance(m,dict) else None) or [])
        hk,inc,em,rb=g("hotkeys"),[f(x) for x in g("incentives")],[f(x) for x in g("emission")],g("block_at_registration"); print("uids",len(hk),"block",getattr(m,"block",None),"sum of shares",round(sum(inc),4))
        for i in sorted(range(len(inc)),key=lambda i:-inc[i])[:24]: print(i,hk[i],"share %.4f"%inc[i],"emission",em[i] if i<len(em) else None,"registered",rb[i] if i<len(rb) else None)
        for k in ("alpha_in","tao_in","alpha_out_emission","moving_price","tempo","blocks_since_last_step","emission_value"):
            v=getattr(m,k,None); print(k,v)
asyncio.run(main())
