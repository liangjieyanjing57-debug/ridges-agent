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
def logs(topics,a,b,addr=PM):
    out=[]; step=b-a+1
    while a<=b:
        z=min(b,a+step-1); r=rpc("eth_getLogs",[dict(address=addr,topics=topics,fromBlock=hex(a),toBlock=hex(z))])
        if not r or "result" not in r:
            if step<=2000: print("give up",a,str(r)[:200]); a=z+1; continue
            step=max(2000,step//4); print("  smaller",step,str(r)[:160] if r else r,flush=True); continue
        out+=r["result"]; a=z+1
        if len(r["result"])<3000: step=int(step*1.7)
        time.sleep(.05)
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
def swaps(pid):
    L=logs([SW,pid],b0,head); r=[]
    for l in L:
        w=W(l["data"]); r.append((int(l["blockNumber"],16),int(l["logIndex"],16),float(I(w[0])),float(I(w[1])),float(int(w[2],16))/2**96,float(int(w[3],16)),I(w[4]),int(w[5],16),l["topics"][2][-40:],l["transactionHash"]))
    return pd.DataFrame(r,columns=["block","li","a0","a1","sp","L","tick","fee","sender","tx"])
M=[]; 
for k,p in P.items():
    s=swaps(p["id"]); s.drop(columns="tx").to_parquet(f"pub/sw_{k}.parquet"); L=logs([ML,p["id"]],0,head); r=[]
    for l in L:
        w=W(l["data"]); r.append((k,int(l["blockNumber"],16),int(l["logIndex"],16),I(w[0]),I(w[1]),str(I(w[2])),int(w[3],16) if int(w[3],16)<2**62 else -1,l["topics"][2][-40:],l["transactionHash"]))
    M+=r; print(k,"swaps",len(s),"liquidity changes",len(r),flush=True)
M=pd.DataFrame(M,columns=["pool","block","li","lo","hi","dL","token","sender","tx"]); M.to_parquet("pub/ml.parquet")
# dollar price of SPY
a="0x"+"0"*24; U="0x5fc5360d0400a0fd4f2af552add042d716f1d168"; spy=P["GOOGL"]["c0"].lower()
c=logs([IN,None,a+spy[2:],a+U[2:]],0,head); C=[]
for l in c:
    w=W(l["data"]); pid=l["topics"][1]; n=rpc("eth_getLogs",[dict(address=PM,topics=[SW,pid],fromBlock=hex(head-90000),toBlock=hex(head))]); C.append((len((n or {}).get("result") or []),pid,int(w[0],16),int(w[2],16)))
C.sort(reverse=True); print("SPY-USDG pools",C[:5]); 
if C: q=swaps(C[0][1]); q["g"]=q.block//270; q.groupby("g").last().reset_index()[["block","sp","tick"]].to_parquet("pub/spyusd.parquet"); print("spy usd",len(q))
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
