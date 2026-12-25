"""public list of reward campaigns on one chain: number of pools and total by start date (no keys, read only)"""
import json,time,urllib.request,os,collections
os.makedirs("pub",exist_ok=True); UA={"User-Agent":"lab/1.0"}
def get(u,n=5):
    for i in range(n):
        time.sleep(.4)
        try: return json.load(urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=60))
        except Exception as e:
            c=getattr(e,"code",None)
            if c in(403,451): break
            time.sleep(10*(i+1) if c==429 else 3)
    print("ERR",u[:120],c,flush=True); return None
O=[]
for pg in range(20):
    r=get(f"https://api.merkl.xyz/v4/opportunities?chainId=4663&type=UNISWAP_V4&items=100&page={pg}") or []; O+=r
    if len(r)<100: break
R=[]
for o in O:
    c=get(f"https://api.merkl.xyz/v4/opportunities/{o['id']}/campaigns") or {}
    for x in c.get("campaigns") or []:
        t=x.get("rewardToken") or {}; R.append(dict(pool=o.get("name"),ident=o.get("identifier"),s=int(x["startTimestamp"]),e=int(x["endTimestamp"]),amount=float(x["amount"])/10**int(t.get("decimals",6)),token=t.get("symbol"),made=x.get("createdAt")))
json.dump(R,open("pub/camp.json","w")); D=collections.defaultdict(list); f=lambda t:time.strftime("%m-%d %H:%M",time.gmtime(t))
for x in R: D[(x["s"],x["token"])].append(x)
print("read at",f(time.time()),"UTC | pools listed",len(O),"campaigns",len(R))
for (s,k),v in sorted(D.items()): print(f(s),"->",f(max(x["e"] for x in v)),k,"pools",len({x["ident"] for x in v}),"total",round(sum(x["amount"] for x in v)),"| made",min(x["made"] or "" for x in v)[:16])
