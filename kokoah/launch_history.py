"""When did each Bittensor subnet start paying miners, and how fast did the pay per participant fall afterwards?

Reads the full metagraph of every subnet at several past blocks (public archive node, no keys) and writes,
per (days_ago, netuid): miner pay, owner/burn share, and pay per coldkey. Used to test the idea that newly
opened pay pools pay far above cost for the first days and then decay as others join.
Writes stats/launch_history.jsonl (one line per subnet per time point) and prints a short summary."""
import asyncio
import json
import os
import time

BLOCKS_PER_DAY = 7200
OFFSETS = [0, 3, 7, 10, 14, 21, 28, 35, 42, 56, 70, 84]
OUT = "stats/launch_history.jsonl"


def f(x):
    try:
        return float(getattr(x, "tao", x) or 0)
    except Exception:
        try:
            return float(str(x))
        except Exception:
            return 0.0


def fallback_usd():
    try:
        return float(json.load(open("stats/coingecko.json"))["bittensor"]["usd"])
    except Exception:
        return None


async def one(snap, sem, n, px, usd, block, t):
    async with sem:
        for attempt in range(3):
            try:
                mg = await asyncio.wait_for(snap.read("metagraph", netuid=n), 120)
                break
            except Exception as e:
                err = repr(e)[:100]
                await asyncio.sleep(3 + 5 * attempt)
        else:
            return {"t": t, "netuid": n, "err": err}
    g = mg.get
    em = [f(x) / 1e9 for x in (g("emission") or [])]
    inc = [f(x) for x in (g("incentives") or [])]
    reg = [int(f(x)) for x in (g("block_at_registration") or [])]
    hks = [str(h) for h in (g("hotkeys") or [])]
    cks = [str(c) for c in (g("coldkeys") or [])]
    owner = str(g("owner_hotkey") or "")
    tempo = int(f(g("tempo") or 360)) or 360
    per_day = BLOCKS_PER_DAY / (tempo + 1)
    a_usd = (px or 0) * (usd or 0)
    nu = len(em)
    paid = [i for i in range(nu) if i < len(inc) and inc[i] > 0]
    own = [i for i in paid if i < len(hks) and hks[i] == owner]
    paid = [i for i in paid if i not in own]
    usd_of = lambda a: a * per_day * a_usd
    by_ck = {}
    for i in paid:
        ck = cks[i][:6] if i < len(cks) else "?"
        d = by_ck.setdefault(ck, [0.0, 0, 9e9])
        d[0] += usd_of(em[i]); d[1] += 1
        if len(reg) == nu:
            d[2] = min(d[2], (block - reg[i]) / BLOCKS_PER_DAY)
    top = sorted(by_ck.items(), key=lambda kv: -kv[1][0])
    return {
        "t": t, "block": block, "netuid": n, "name": str(g("name") or "")[:24],
        "reg_at": int(f(g("network_registered_at") or 0)), "tempo": tempo, "px": px, "usd": usd,
        "miner_usd": round(sum(usd_of(em[i]) for i in paid), 1),
        "burn_usd": round(sum(usd_of(em[i]) for i in own), 1),
        "n_paid": len(paid), "n_ck": len(by_ck),
        "cks": [[ck, round(d[0], 1), d[1], round(d[2], 1)] for ck, d in top[:15]],
        "burn_cost_tao": f(g("burn")) / 1e9 if f(g("burn")) > 1000 else f(g("burn")),
    }


async def main():
    import bittensor as bt
    os.makedirs("stats", exist_ok=True)
    fb = fallback_usd()
    out = open(OUT, "w")
    t0 = time.time()
    async with bt.Client("finney") as c:
        head = await c.block()
        for t in OFFSETS:
            block = head - t * BLOCKS_PER_DAY
            try:
                snap = await c.at(block)
                prices = await asyncio.wait_for(snap.read("alpha_prices"), 120)
            except Exception as e:
                print("HIST point failed", t, repr(e)[:150], flush=True)
                continue
            usd = None
            try:
                p = await asyncio.wait_for(snap.read("tao_usd_price"), 60)
                usd = p.get("feed_usd") or p.get("accepted_usd")
            except Exception as e:
                print("HIST no oracle at", t, repr(e)[:80], flush=True)
            usd_src = "oracle" if usd else "now"
            usd = usd or fb
            nets = sorted(int(k) for k in prices.keys() if int(k) != 0)
            sem = asyncio.Semaphore(6)
            rows = await asyncio.gather(*[one(snap, sem, n, f(prices.get(n)), usd, block, t) for n in nets])
            ok = 0
            for r in rows:
                r["usd_src"] = usd_src
                out.write(json.dumps(r) + "\n")
                ok += "err" not in r
            out.flush()
            print(f"HIST t={t}d block={block} usd={usd} ({usd_src}) ok={ok}/{len(rows)} elapsed={time.time()-t0:.0f}s", flush=True)
            if time.time() - t0 > 40 * 60:
                print("HIST stopping early (time budget)", flush=True)
                break
    out.close()


asyncio.run(main())
