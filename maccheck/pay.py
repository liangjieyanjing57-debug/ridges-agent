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
        ck,ast=g("coldkeys"),[f(x) for x in g("alpha_stake")]
        W=sys.argv[2:]
        for i,h in enumerate(hk):
            if any(str(h).startswith(w) for w in W): print("KING",i,h,"coldkey",ck[i] if i<len(ck) else None,"share",inc[i],"emission",em[i],"registered",rb[i],"stake",ast[i] if i<len(ast) else None)
        for w in W:
            if not any(str(h).startswith(w) for h in hk): print("KING",w,"is not registered on the subnet now")
        try:
            sn=await c.read("subnet",netuid=N); print("subnet",{k:str(getattr(sn,k,None)) for k in ("price","tao_in","alpha_in","tempo","block","blocks_since_last_step")})
        except Exception as e: print("subnet read",repr(e)[:200])
asyncio.run(main())
