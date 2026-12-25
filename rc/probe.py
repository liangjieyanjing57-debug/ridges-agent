"""public market data, first look: campaign list, chain node limits (no keys, read only)"""
import json,time,urllib.request,os
os.makedirs("pub",exist_ok=True); UA={"User-Agent":"lab/1.0","Content-Type":"application/json"}; RPC="https://rpc.mainnet.chain.robinhood.com"
def get(u,d=None,n=4):
    for i in range(n):
        try: return json.load(urllib.request.urlopen(urllib.request.Request(u,data=d,headers=UA),timeout=60))
        except Exception as e:
            err=repr(e)
            if hasattr(e,"read"):
                try: err+=e.read()[:300].decode(errors="replace")
                except Exception: pass
            if any(c in err for c in ("403","451")): break      # refused: stop asking
            time.sleep(1.5*(i+1))
    print("ERR",u[:140],err[:400],flush=True); return None
def rpc(m,p): return get(RPC,json.dumps(dict(jsonrpc="2.0",id=1,method=m,params=p)).encode(),3)
IDS={"GOOGL":"14004416785240417542","TSLA":"17778470163363921977","MU":"2802800734324954374","NVDA":"9000645432624231870","AMD":"18136137288500981383","AAPL":"10830254674108450492","PLTR":"14489944668200914951","MSTR":"15415731259173835880","HIMS":"6733760883843884853","META":"3723537608105944138","QQQ":"4870744992928585243","MSFT":"8965519953593779974"}
O={}
for k,i in IDS.items():
    o=get(f"https://api.merkl.xyz/v4/opportunities/{i}"); c=get(f"https://api.merkl.xyz/v4/opportunities/{i}/campaigns"); O[k]=dict(opp=o,camp=c); time.sleep(.3)
    cc=(c or {}).get("campaigns") or []; print(k,(o or {}).get("identifier"),(o or {}).get("name"),(o or {}).get("tvl"),[(time.strftime('%m-%d %H',time.gmtime(int(x['startTimestamp']))),x.get('amount'),(x.get('params') or {}).get('weightFees')) for x in cc])
json.dump(O,open("pub/merkl.json","w"))
r=rpc("eth_blockNumber",[]); print("head",r)
if r:
    b=int(r["result"],16); B=lambda n:int(rpc("eth_getBlockByNumber",[hex(n),False])["result"]["timestamp"],16); t=B(b); print("time",t,"gas price",rpc("eth_gasPrice",[]))
    for d in (10**4,10**6,10**7): print("blocks back",d,"seconds",t-B(b-d))
    SW="0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"; ML="0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec"; PM="0x8366a39cc670b4001a1121b8f6a443a643e40951"; ids=[O[k]["opp"]["identifier"] for k in O if O[k]["opp"]]
    for d in (1000,10000,100000,1000000,10000000):
        t0=time.time(); r=rpc("eth_getLogs",[dict(address=PM,topics=[[SW,ML],ids],fromBlock=hex(b-d),toBlock=hex(b))]); print("getLogs",d,round(time.time()-t0,1),len(r["result"]) if r and "result" in r else str(r)[:300],flush=True)
        if r and r.get("result"): print(json.dumps(r["result"][-1])[:900])
