"""public market records of an earlier period, read slowly (no keys, read only)"""
import json,time,urllib.request,os,sys,numpy as np,pandas as pd
os.makedirs("pub",exist_ok=True); UA={"User-Agent":"lab/1.0","Content-Type":"application/json"}; RPC="https://rpc.mainnet.chain.robinhood.com"; PM="0x8366a39cc670b4001a1121b8f6a443a643e40951"; SW="0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"; Q=json.load(open("rc/list.json")); ST=time.time(); A,B=1795694400,1796911200; N=[0,0]
def ask(u,d=None,wait=.7):
    for i in range(8):
        time.sleep(wait); N[0]+=1
        try: return json.load(urllib.request.urlopen(urllib.request.Request(u,data=d,headers=UA),timeout=90))
        except Exception as e:
            c=getattr(e,"code",None); N[1]+=1
            if c==429: time.sleep(min(120,float(e.headers.get("Retry-After") or 15*(i+1)))); continue
            if c in (403,451): print("refused"); return None
            time.sleep(5)
    return None
rpc=lambda m,p: ask(RPC,json.dumps(dict(jsonrpc="2.0",id=1,method=m,params=p)).encode())
bt=lambda n: int(rpc("eth_getBlockByNumber",[hex(n),False])["result"]["timestamp"],16)
def find(ts,a,b):
    while b-a>1:
        m=(a+b)//2
        if bt(m)<ts: a=m
        else: b=m
    return b
e=find(B,133_000_000,137_000_000); s=find(A,118_000_000,e); print("window",s,e,round(time.time()-ST),flush=True)
I=lambda h:(lambda v:v-(1<<256) if v>>255 else v)(int(h,16)); stamp=False
for q in Q:
    a=s; step=(e-s)//6; R=[]
    while a<=e:
        z=min(e,a+step-1); r=rpc("eth_getLogs",[dict(address=PM,topics=[SW,q["id"]],fromBlock=hex(a),toBlock=hex(z))])
        if not r or "result" not in r:
            step=max(3000,step//2); continue
        for l in r["result"]:
            d=l["data"]; w=[d[2+64*i:66+64*i] for i in range(6)]; R.append((int(l["blockNumber"],16),int(l["logIndex"],16),float(int(w[2],16))/2**96,float(int(w[3],16)),I(w[4]),int(w[5],16),int(l.get("blockTimestamp","0x0"),16)))
        if len(r["result"])<4000: step=int(step*1.5)
        a=z+1
    f=pd.DataFrame(R,columns=["block","li","sp","L","tick","fee","ts"]); f.to_parquet(f"pub/sw_{q['n']}.parquet"); stamp=stamp or (len(f) and f.ts.max()>0); print(q["n"],len(f),"rows",N,round(time.time()-ST),"s",flush=True)
g=np.unique(np.r_[np.arange(s,e,50000),e]); pd.DataFrame(dict(block=g,t=[bt(int(x)) for x in g])).to_parquet("pub/blocks.parquet"); print("clock",len(g),"stamps in rows",bool(stamp),round(time.time()-ST),flush=True)
ix={}; Z=[]
for q in Q:
    for c in q["c"]:
        for pg in range(60):
            r=ask(f"https://api.merkl.xyz/v4/rewards?chainId=4663&campaignId={c}&items=100&page={pg}",wait=.4); r=r if isinstance(r,list) else (r or {}).get("rewards",[])
            for x in r: Z.append((q["n"],ix.setdefault(str(x.get("recipient")).lower(),len(ix)),str(x.get("amount")),str(x.get("reason")) if str(x.get("reason")).isdigit() else ""))
            if len(r)<100: break
    pd.DataFrame(Z,columns=["n","i","a","p"]).to_parquet("pub/list.parquet")
print("list",len(Z),N,round(time.time()-ST))
