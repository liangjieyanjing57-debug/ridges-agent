"""Public data for three candidate subnets (no keys): SN48 stakes, SN77 LP inputs, SN19 node stats.
Writes stats/cand3/*.json and prints CAND3 lines."""
import asyncio
import json
import os
import re
import urllib.request

OUT = "stats/cand3"
os.makedirs(OUT, exist_ok=True)


def get(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (research; read-only)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def save(name, data):
    with open(os.path.join(OUT, name), "wb") as f:
        f.write(data if isinstance(data, bytes) else json.dumps(data, default=str).encode())


def f(x):
    try:
        return float(getattr(x, "tao", x) or 0)
    except Exception:
        try:
            return float(str(x))
        except Exception:
            return 0.0


# ---------- SN77 public API ----------
for path in ("allVotes", "allHolders", "allMiners", "weights", "positions", "pools"):
    try:
        b = get(f"https://77.creativebuilds.io/{path}")
        save(f"sn77_{path}.json", b)
        print("CAND3 sn77", path, len(b), "bytes")
    except Exception as e:
        print("CAND3 sn77", path, "ERR", repr(e)[:150])

# ---------- SN19 miners page and whatever data URLs it references ----------
try:
    html = get("https://blockmachine.io/miners").decode("utf-8", "ignore")
    save("sn19_miners.html", html.encode())
    urls = set(re.findall(r'https?://[A-Za-z0-9._/\-?=&%:]+', html))
    scripts = re.findall(r'src="([^"]+\.js[^"]*)"', html)
    found = set()
    for s in scripts[:40]:
        u = s if s.startswith("http") else "https://blockmachine.io" + (s if s.startswith("/") else "/" + s)
        try:
            js = get(u).decode("utf-8", "ignore")
            for m in re.findall(r'["\'`](/api/[A-Za-z0-9_/\-{}$.?=&]+|https?://[A-Za-z0-9._\-]+/api/[A-Za-z0-9_/\-{}$.?=&]+)', js):
                found.add(m)
            for m in re.findall(r'https?://api[A-Za-z0-9._\-]*\.[a-z]+[A-Za-z0-9_/\-]*', js):
                found.add(m)
        except Exception as e:
            print("CAND3 sn19 js ERR", u[:80], repr(e)[:80])
    found |= {u for u in urls if "/api" in u}
    save("sn19_api_candidates.json", sorted(found))
    print("CAND3 sn19 api candidates:", sorted(found)[:60])
    for u in sorted(found)[:60]:
        if "{" in u or "$" in u:
            continue
        full = u if u.startswith("http") else "https://blockmachine.io" + u
        try:
            b = get(full, 30)
            safe = re.sub(r"[^A-Za-z0-9]+", "_", full)[-80:]
            save(f"sn19_api_{safe}.json", b)
            print("CAND3 sn19 GET ok", full, len(b))
        except Exception as e:
            print("CAND3 sn19 GET fail", full, repr(e)[:80])
except Exception as e:
    print("CAND3 sn19 page ERR", repr(e)[:150])


# ---------- metagraphs (stakes, incentives) ----------
async def mg():
    import bittensor as bt
    async with bt.Client("finney") as c:
        prices = await c.read("alpha_prices")
        try:
            p = await c.read("tao_usd_price")
            usd = p.get("feed_usd") or p.get("accepted_usd")
        except Exception:
            usd = None
        out = {"tao_usd": usd}
        for n in (48, 77, 19):
            m = await c.read("metagraph", netuid=n)
            keys = list(m.keys()) if hasattr(m, "keys") else []
            g = m.get
            n_u = len(g("hotkeys") or [])
            rows = []
            for i in range(n_u):
                def v(k):
                    arr = g(k)
                    try:
                        return arr[i]
                    except Exception:
                        return None
                rows.append({
                    "uid": i, "hotkey": str(v("hotkeys")), "coldkey": str(v("coldkeys")),
                    "alpha_stake": f(v("alpha_stake")), "tao_stake": f(v("tao_stake")), "total_stake": f(v("total_stake")),
                    "incentive": f(v("incentives")), "emission_alpha_per_tempo": f(v("emission")) / 1e9,
                    "dividends": f(v("dividends")), "reg_block": f(v("block_at_registration")),
                    "axon": str(v("axons"))[:120],
                })
            out[n] = {"keys": keys, "px": f(prices.get(n)), "tempo": f(g("tempo")), "owner_hotkey": str(g("owner_hotkey")),
                      "block": f(g("block")), "rows": rows}
            print("CAND3 metagraph", n, "uids", n_u, "keys", keys[:80])
        save("metagraphs.json", out)


try:
    asyncio.run(mg())
except Exception as e:
    print("CAND3 metagraph ERR", repr(e)[:200])
