"""public reads only: every open door's public facts, the terms text, and the chain (fee estimate for a public address, nothing signed or sent)"""
import json,sys,os
ROOT=sys.argv[1]; sys.path.insert(0,ROOT); os.environ["CARBON_CHAIN_NETWORK"]="finney"
from carbon.development_session.direct_submission import read_intake
from carbon.development_session import submission_terms as st
from carbon.reconstruction.served_recipe_contract import registered
E=[x for x in json.load(open(ROOT+"/scripts/dev/miner_launchpad/published_endpoints.json"))["endpoints"] if x["network"]=="finney"]; new={}
key=lambda v:tuple(int(p) for p in v.split("."))
for x in E:
    if x["challenge"] not in new or key(x["version"])>key(new[x["challenge"]]["version"]): new[x["challenge"]]=x
seen={}
for c,x in sorted(new.items()):
    try: f=read_intake(x["intake_url"])
    except Exception as e: print(c,x["version"],"ERR",type(e).__name__,str(e)[:120]); continue
    t=st.required(f)
    try: same=registered(c,x["version"]).digest in [k.get("digest") for k in f.get("served_contracts",[])]
    except (LookupError,ImportError) as e: same=type(e).__name__
    print(c,x["version"],"closed" if f.get("closed_to_new_submissions") else "open","same contract",same,"fee",json.dumps(f.get("fee"))[:260],"terms",t)
    if t and t.sha256 not in seen: seen[t.sha256]=st.fetch_text(x["intake_url"],t).decode()
    keys=sorted(f)
    print("FACTS",c,x["version"],json.dumps(f,sort_keys=True))
print("facts keys",keys)
for h,t in seen.items(): print("===== terms",h); print(t)
from carbon.chain import networks
from carbon.chain.models import CARBON_NETUID,CARBON_NETWORK,ChainContext
from carbon.chain.fee_poster import SdkFeeBurnChain
b=networks.BOUND; ctx=ChainContext(network=CARBON_NETWORK,endpoint=b.endpoints[0],provider=b.chain_id,genesis_hash=b.genesis_hash,netuid=CARBON_NETUID); x=E[0]; ch=SdkFeeBurnChain(ctx)
u,fee=ch.prepare_and_estimate(hotkey=x["receiver_hotkey"],receiver=x["receiver_hotkey"],netuid=CARBON_NETUID,challenge_id=x["challenge"],amount_rao=12_500_000,limit_price_rao=10**12)
print("chain ok, estimated transaction fee (rao):",fee,"payload bytes",len(str(u["payload"]))); print("finalized block",ch.finalized_block())
