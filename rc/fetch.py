"""public chain logs of a few pools and public reward lists -> pub/*.parquet (no keys, read only)"""
import json,time,urllib.request,os,sys,numpy as np,pandas as pd
os.makedirs("pub",exist_ok=True); UA={"User-Agent":"lab/1.0","Content-Type":"application/json"}; RPC="https://rpc.mainnet.chain.robinhood.com"; PM="0x8366a39cc670b4001a1121b8f6a443a643e40951"
SW="0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"; ML="0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec"; IN="0xdd466e674ea557f56295e2d0218a125ea4b4f0f6f3307b95f85e6110838d6438"; TR="0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
P=json.load(open("rc/pools.json")); T0=1796821200
def get(u,d=None,n=6):
    for i in range(n):
        try: return json.load(urllib.request.urlopen(urllib.request.Request(u,data=d,headers=UA),timeout=90))
        except Exception as e:
            err=repr(e)
            if hasattr(e,"read"):
                try: err+=e.read()[:300].decode(errors="replace")
                except Exception: pass
            if any(c in err for c in ("403","451")): break
            time.sleep(2*(i+1))
    print("ERR",u[:120],err[:300],flush=True); return None
def rpc(m,p): return get(RPC,json.dumps(dict(jsonrpc="2.0",id=1,method=m,params=p)).encode())
ST=time.time()
def logs(topics,a,b,addr=PM,step=100000,tag=""):
    """fixed pieces of the size the node allows; a piece with too many rows is cut in half"""
    out=[]; todo=[(x,min(b,x+step-1)) for x in range(a,b+1,step)][::-1]; n=0
    while todo:
        x,y=todo.pop(); r=get(RPC,json.dumps(dict(jsonrpc="2.0",id=1,method="eth_getLogs",params=[dict(address=addr,topics=topics,fromBlock=hex(x),toBlock=hex(y))])).encode(),2)
        if not r or "result" not in r:
            if y-x<500: print("give up",x,y,str(r)[:200],flush=True); continue
            m=(x+y)//2; todo+=[(m+1,y),(x,m)]; continue
        out+=r["result"]; n+=1
        if n%100==0: print("  ",tag,n,"pieces",len(out),"rows, left",len(todo),round(time.time()-ST),"s",flush=True)
    return out
head=int(rpc("eth_blockNumber",[])["result"],16)-50
def bt(n): return int(rpc("eth_getBlockByNumber",[hex(n),False])["result"]["timestamp"],16)
def find(ts):
    a,b=head-40_000_000,head
    while b-a>1:
        m=(a+b)//2
        if bt(m)<ts: a=m
        else: b=m
    return b
b0=find(T0); grid=np.unique(np.r_[np.arange(b0,head,20000),head]); G=[bt(int(x)) for x in grid]; pd.DataFrame(dict(block=grid,t=G)).to_parquet("pub/blocks.parquet"); print("window",b0,head,G[0],G[-1],flush=True)
I=lambda h:(lambda v:v-(1<<256) if v>>255 else v)(int(h,16))
W=lambda d:[d[2+64*i:66+64*i] for i in range((len(d)-2)//64)]
NM={p["id"].lower():k for k,p in P.items()}; IDS=list(NM)
def table(L):
    r=[]
    for l in L:
        w=W(l["data"]); r.append((NM.get(l["topics"][1].lower(),"x"),int(l["blockNumber"],16),int(l["logIndex"],16),float(I(w[0])),float(I(w[1])),float(int(w[2],16))/2**96,float(int(w[3],16)),I(w[4]),int(w[5],16),l["topics"][2][-40:]))
    return pd.DataFrame(r,columns=["pool","block","li","a0","a1","sp","L","tick","fee","sender"])
S=table(logs([SW,IDS],b0,head,tag="swaps"))
for k in P: q=S[S["pool"]==k].drop(columns="pool"); q.to_parquet(f"pub/sw_{k}.parquet"); print(k,"swaps",len(q),flush=True)
r=[]
for l in logs([ML,IDS],max(0,head-150_000_000),head,tag="changes"):
    w=W(l["data"]); r.append((NM[l["topics"][1].lower()],int(l["blockNumber"],16),int(l["logIndex"],16),I(w[0]),I(w[1]),str(I(w[2])),int(w[3],16) if int(w[3],16)<2**62 else -1,l["topics"][2][-40:],l["transactionHash"]))
M=pd.DataFrame(r,columns=["pool","block","li","lo","hi","dL","token","sender","tx"]); M.to_parquet("pub/ml.parquet"); print("liquidity changes",M.groupby("pool").size().to_dict(),"first block",M.block.min(),flush=True)
# dollar price of SPY: one short look every 15 minutes at the pool with a dollar side
z="0x"+"0"*24; U="0x5fc5360d0400a0fd4f2af552add042d716f1d168"; spy=P["GOOGL"]["c0"].lower()
c=logs([IN,z+spy[2:]],0,1) if False else []
# who and what it cost: receipts of the liquidity changes in the window
tx=M[M.block>=b0].tx.unique(); R=[]
for i in range(0,len(tx),40):
    d=json.dumps([dict(jsonrpc="2.0",id=j,method="eth_getTransactionReceipt",params=[t]) for j,t in enumerate(tx[i:i+40])]).encode(); r=get(RPC,d)
    if isinstance(r,dict): r=[rpc("eth_getTransactionReceipt",[t]) for t in tx[i:i+40]]
    for x in r or []:
        x=(x or {}).get("result")
        if x: R.append((x["transactionHash"],x["from"],x.get("to"),int(x["gasUsed"],16),int(x["effectiveGasPrice"],16),int(x["blockNumber"],16)))
    time.sleep(.1)
pd.DataFrame(R,columns=["tx","from","to","gas","price","block"]).to_parquet("pub/tx.parquet"); print("receipts",len(R),"of",len(tx),flush=True)
# reward lists
Q=[]
for k,p in P.items():
    for c in p["camps"]:
        for pg in range(40):
            r=get(f"https://api.merkl.xyz/v4/rewards?chainId=4663&campaignId={c['id']}&items=100&page={pg}",n=3)
            if not r: break
            for x in (r if isinstance(r,list) else r.get("rewards",[])): Q.append((k,c["s"],x.get("recipient"),str(x.get("amount")),str(x.get("pending")),str(x.get("claimed")),x.get("reason")))
            if len(r)<100: break
            time.sleep(.2)
pd.DataFrame(Q,columns=["pool","start","who","amount","pending","claimed","reason"]).to_parquet("pub/rewards.parquet"); print("reward rows",len(Q)); print(Q[:3])
