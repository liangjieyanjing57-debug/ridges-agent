"""public chain records, slowly: who holds the listed position numbers, cost of a few transactions, public reward list (no keys, read only)"""
import json,time,urllib.request,os,pandas as pd
os.makedirs("pub",exist_ok=True); UA={"User-Agent":"lab/1.0","Content-Type":"application/json"}; RPC="https://rpc.mainnet.chain.robinhood.com"; A=json.load(open("rc/ask.json")); P=json.load(open("rc/pools.json")); ST=time.time()
def ask(u,d=None,wait=1.0):
    for i in range(8):
        time.sleep(wait)
        try: return json.load(urllib.request.urlopen(urllib.request.Request(u,data=d,headers=UA),timeout=60))
        except Exception as e:
            c=getattr(e,"code",None)
            if c==429: w=float((e.headers.get("Retry-After") or 20*(i+1))); print("slow down",w,flush=True); time.sleep(min(w,120)); continue
            if c in (403,451): print("refused",u[:80]); return None
            print("ERR",repr(e)[:200],flush=True); time.sleep(5)
    return None
rpc=lambda m,p: ask(RPC,json.dumps(dict(jsonrpc="2.0",id=1,method=m,params=p)).encode())
R=[]
for t in A["tx"]:
    x=(rpc("eth_getTransactionReceipt",[t]) or {}).get("result")
    if x: R.append((t,x["from"],x["to"],int(x["gasUsed"],16),int(x["effectiveGasPrice"],16)))
pd.DataFrame(R,columns=["tx","from","to","gas","price"]).to_parquet("pub/gas.parquet"); print("receipts",len(R),round(time.time()-ST),flush=True)
Q=[]
for k in ("GOOGL","TSLA","NVDA","AMD","HIMS","MU"):
    c=P[k]["camps"][1]
    for pg in range(30):
        r=ask(f"https://api.merkl.xyz/v4/rewards?chainId=4663&campaignId={c['id']}&items=100&page={pg}",wait=.5); r=r if isinstance(r,list) else (r or {}).get("rewards",[])
        for x in r: Q.append((k,x.get("recipient"),str(x.get("amount")),str(x.get("pending")),str(x.get("claimed")),str(x.get("reason"))[:60]))
        if len(r)<100: break
    print(k,"reward rows",len(Q),Q[-1:] ,flush=True)
pd.DataFrame(Q,columns=["pool","who","amount","pending","claimed","reason"]).to_parquet("pub/rewards.parquet")
TR="0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"; PMG="0x58daec3116aae6d93017baaea7749052e8a04fa7"; T=A["tokens"]; O=[]
# owner = the last receiver in the transfer record; numbers rise with time, so each group is looked for in its own piece of blocks
head=int(rpc("eth_blockNumber",[])["result"],16)
def find(ids,a,b):
    r=rpc("eth_getLogs",[dict(address=PMG,topics=[TR,"0x"+"0"*64,None,["0x%064x"%i for i in ids]],fromBlock=hex(a),toBlock=hex(b))]); return (r or {}).get("result")
left=T[:]; a=A["b0"]
while left and a<head:
    b=min(head,a+99999); g=find(left[:900],a,b)
    if g is None: print("piece failed",a,flush=True); a=b+1; continue
    for l in g: O.append((int(l["topics"][3],16),"0x"+l["topics"][2][-40:],int(l["blockNumber"],16)))
    got={x[0] for x in O}; left=[x for x in left if x not in got]; a=b+1
    if len(O)%10==0: pd.DataFrame(O,columns=["token","who","block"]).to_parquet("pub/own.parquet")
pd.DataFrame(O,columns=["token","who","block"]).to_parquet("pub/own.parquet"); print("owners",len(O),"of",len(T),round(time.time()-ST),"s")
