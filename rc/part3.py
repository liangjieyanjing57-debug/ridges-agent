"""public list of an earlier period, numbers only (no keys, read only)"""
import json,time,urllib.request,os,re,pandas as pd
os.makedirs("pub",exist_ok=True); UA={"User-Agent":"lab/1.0"}; ix={}; Z=[]; seen=set()
def ask(u):
    for i in range(6):
        time.sleep(.5)
        try: return json.load(urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=60))
        except Exception as e:
            c=getattr(e,"code",None)
            if c in (403,451): return None
            time.sleep(15*(i+1) if c==429 else 4)
for q in json.load(open("rc/list.json")):
    for c in q["c"]:
        for pg in range(60):
            r=ask(f"https://api.merkl.xyz/v4/rewards?chainId=4663&campaignId={c}&items=100&page={pg}"); r=r if isinstance(r,list) else (r or {}).get("rewards",[])
            for x in r:
                s=str(x.get("reason")); f=re.sub(r"[0-9a-fA-F]{6,}","#",re.sub(r"\d+","9",s)); 
                if f not in seen and len(seen)<6: seen.add(f); print("form",f[:80])
                n=re.findall(r"(?<![0-9a-zA-Z])\d{3,9}(?![0-9a-zA-Z])",s); Z.append((q["n"],ix.setdefault(str(x.get("recipient")).lower(),len(ix)),str(x.get("amount")),n[-1] if n else ""))
            if len(r)<100: break
d=pd.DataFrame(Z,columns=["n","i","a","p"]); d.to_parquet("pub/list.parquet"); print(len(d),(d.p!="").mean())
