import json, os, re, urllib.request, time
os.makedirs("out", exist_ok=True)
UA={"User-Agent":"Mozilla/5.0 (research script)"}
def get(url, name, binary=False):
    try:
        req=urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=40) as r:
            b=r.read()
        open(f"out/{name}","wb").write(b)
        print("OK", url, len(b)); return b
    except Exception as e:
        print("ERR", url, repr(e)[:200]); return None
# Score SN44
b=get("https://turbo.scoredata.me/manifest/index.json","score_manifest_index.json")
if b:
    idx=json.loads(b)
    def key(p):
        m=re.search(r"(\d+)-", p); return int(m.group(1)) if m else -1
    idx=sorted(idx,key=key)
    for p in idx[-3:]:
        get("https://turbo.scoredata.me/"+p.lstrip("/"), "score_"+p.replace("/","_"))
b=get("https://turbo.scoredata.me/manako/winners/index.json","score_winners_index.json")
if b:
    idx=json.loads(b)
    def key2(p):
        m=re.search(r"(\d+)\.json", p); return int(m.group(1)) if m else -1
    idx=sorted(idx,key=key2)
    for p in idx[-2:]:
        get("https://turbo.scoredata.me/"+p.lstrip("/"), "score_"+p.replace("/","_"))
    # one from ~7 days earlier for comparison
    if len(idx)>60: get("https://turbo.scoredata.me/"+idx[-60].lstrip("/"), "score_old_"+idx[-60].replace("/","_"))
# Kokoah SN39
get("https://api.kokoah.com/subnet/leaderboard","kokoah_leaderboard.json")
get("https://api.kokoah.com/miners","kokoah_miners.json")
# Targon SN4
get("https://tower.targon.com/api/v2/auctions","targon_auctions.json")
# Signet SN133
for p in ["/api/v1/settings","/api/v1/rounds","/api/v1/rounds/current","/api/v1/leaderboard","/api/v1/winners"]:
    get("https://signtech.ai"+p, "signet"+p.replace("/","_")+".json")
