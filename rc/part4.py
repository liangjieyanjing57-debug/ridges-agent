"""public market records of a given time window, read slowly (no keys, read only): part4.py START END [END ...] (unix seconds): the latest END that is over is used"""
import json,time,urllib.request,os,sys,numpy as np,pandas as pd
os.makedirs("pub",exist_ok=True); UA={"User-Agent":"lab/1.0","Content-Type":"application/json"}; RPC="https://rpc.mainnet.chain.robinhood.com"; PM="0x8366a39cc670b4001a1121b8f6a443a643e40951"; SW="0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"; ML="0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec"
P=json.load(open("rc/pools.json")); ST=time.time(); A=int(sys.argv[1]); B=max([int(x) for x in sys.argv[2:] if int(x)<time.time()],default=0); N=[0,0]; REF=["0xe1ae6a4c6ccc9f037389a8d50a4f577bde1a9fe01d85d88ecbbd39955ce53288"]
if not B: sys.exit("window not over yet")
def rpc(m,p):
    d=json.dumps(dict(jsonrpc="2.0",id=1,method=m,params=p)).encode()
    for i in range(10):
        time.sleep(.7); N[0]+=1
        try: return json.load(urllib.request.urlopen(urllib.request.Request(RPC,data=d,headers=UA),timeout=90))
        except Exception as e:
            c=getattr(e,"code",None); N[1]+=1
            if c==429: time.sleep(min(120,float(e.headers.get("Retry-After") or 15*(i+1)))); continue
            if c in (403,451): sys.exit("refused")
            time.sleep(5)
bt=lambda n: int(rpc("eth_getBlockByNumber",[hex(n),False])["result"]["timestamp"],16)
def find(ts,a,b):
    while b-a>1:
        m=(a+b)//2
        if bt(m)<ts: a=m
        else: b=m
    return b
h=int(rpc("eth_blockNumber",[])["result"],16)-50; e=find(B,146_000_000,h); s=find(A,145_000_000,e); print("window",s,e,round(time.time()-ST),flush=True)
I=lambda x:(lambda v:v-(1<<256) if v>>255 else v)(int(x,16)); W=lambda d:[d[2+64*i:66+64*i] for i in range((len(d)-2)//64)]
def logs(top,step):
    a=s; R=[]
    while a<=e:
        z=min(e,a+step-1); r=rpc("eth_getLogs",[dict(address=PM,topics=top,fromBlock=hex(a),toBlock=hex(z))])
        if not r or "result" not in r:
            step=max(2000,step//2); continue
        R+=r["result"]
        if len(r["result"])<4000: step=int(step*1.5)
        a=z+1
    return R
def sw(L): return pd.DataFrame([(int(l["blockNumber"],16),int(l["logIndex"],16),float(int(w[2],16))/2**96,float(int(w[3],16)),I(w[4]),int(w[5],16)) for l in L for w in [W(l["data"])]],columns=["block","li","sp","L","tick","fee"])
for k,p in P.items(): f=sw(logs([SW,p["id"]],300000)); f.to_parquet(f"pub/sw_{k}.parquet"); print(k,len(f),N,round(time.time()-ST),"s",flush=True)
f=pd.concat([sw(logs([SW,i],300000)) for i in REF]).sort_values(["block","li"]); f.to_parquet("pub/spyusd.parquet"); print("ref",len(f),flush=True)
NM={p["id"].lower():k for k,p in P.items()}; r=[]
for l in logs([ML,list(NM)],150000): w=W(l["data"]); r.append((NM[l["topics"][1].lower()],int(l["blockNumber"],16),int(l["logIndex"],16),I(w[0]),I(w[1]),str(I(w[2]))))
pd.DataFrame(r,columns=["pool","block","li","lo","hi","dL"]).to_parquet("pub/ml.parquet"); print("changes",len(r),N,round(time.time()-ST),flush=True)
g=np.unique(np.r_[np.arange(s,e,15000),e]); pd.DataFrame(dict(block=g,t=[bt(int(x)) for x in g])).to_parquet("pub/blocks.parquet"); print("clock",len(g),N,round(time.time()-ST))

def coin(k):
    R=[]; t=A-7200
    while t<B+900:
        u=f"https://api.exchange.coinbase.com/products/{k}-USD/candles?granularity=300&start={int(t)}&end={int(t+299*300)}"; time.sleep(.5)
        try: R+=[(int(x[0])+300,float(x[4])) for x in json.load(urllib.request.urlopen(urllib.request.Request(u,headers={"User-Agent":"lab/1.0"}),timeout=60))]
        except Exception as e: print("coin",k,getattr(e,"code",e)); 
        t+=300*300
    return pd.DataFrame(R,columns=["t","close"]).drop_duplicates("t").sort_values("t").assign(asset=k)
f=pd.concat([coin("ETH"),coin("BTC")]); f.to_parquet("pub/coin.parquet"); print("coin",len(f),round(time.time()-ST))
