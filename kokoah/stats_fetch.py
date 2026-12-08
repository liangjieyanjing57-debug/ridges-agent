"""Fetch Kokoah's public subnet stats plus TAO and SN39 alpha prices (run in CI; no keys)."""
import json
import os
import urllib.request

UA = {"User-Agent": "Mozilla/5.0 (kokoah-stats)", "Accept": "application/json"}
os.makedirs("stats", exist_ok=True)


def get(url, name, data=None):
    try:
        req = urllib.request.Request(url, headers=dict(UA, **({"Content-Type": "application/json"} if data else {})),
                                     data=json.dumps(data).encode() if data else None)
        with urllib.request.urlopen(req, timeout=40) as r:
            b = r.read()
        open(f"stats/{name}", "wb").write(b)
        print("OK", url, len(b))
        return b
    except Exception as e:
        print("ERR", url, repr(e)[:200])
        return None


base = "https://api.kokoah.com"
for p in ["/subnet", "/subnet/leaderboard", "/subnet/stats", "/subnet/history", "/subnet/days", "/subnet/pool",
          "/subnet/config", "/subnet/rules", "/miners", "/v1/subnet", "/v1/subnet/leaderboard", "/v1/public-config"]:
    get(base + p, "kokoah" + p.replace("/", "_") + ".json")
get("https://api.coingecko.com/api/v3/simple/price?ids=bittensor,hyperliquid&vs_currencies=usd,jpy", "coingecko.json")
get("https://api.hyperliquid.xyz/info", "hl_meta_ctxs.json", {"type": "metaAndAssetCtxs"})
try:
    import bittensor as bt
    st = bt.Subtensor("finney")
    info = st.subnet(39)
    out = {"block": st.get_current_block(), "price_tao_per_alpha": float(info.price.tao),
           "alpha_in": float(info.alpha_in.tao), "tao_in": float(info.tao_in.tao), "name": str(getattr(info, "subnet_name", ""))}
    json.dump(out, open("stats/sn39_chain.json", "w"))
    print("OK chain", out)
except Exception as e:
    print("ERR chain", repr(e)[:300])
