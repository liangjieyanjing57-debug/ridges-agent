"""Snapshot of who holds each UID on the flat-pay subnets, so we can measure how long a newly
registered UID survives and what it earns before it is pruned. No keys; read-only chain reads.
Writes stats/uid_watch.json."""
import asyncio
import json
import os
import time

NETS = [int(x) for x in os.environ.get("UID_WATCH_NETS", "101,33,79,5,24,22,32,28,7").split(",")]
AUTO_MAX = 6  # extra subnets added from today's scan when newcomers there are being paid
FULL_HK = {28}


def auto_nets():
    """Subnets whose recent registrants are already paid, fewest UIDs to the daily target first."""
    try:
        import sys
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from target import newcomer_signal, uids_needed, usd_jpy
        rows = json.load(open("stats/subnet_scan.json")).get("rows", [])
        rate = usd_jpy()
        cand = [(uids_needed(r, rate)[0] or 10 ** 9, r["netuid"]) for r in rows if "err" not in r and newcomer_signal(r)]
        return [n for _, n in sorted(cand) if n not in NETS][:AUTO_MAX]
    except Exception as e:
        print("auto_nets skipped:", repr(e)[:120])
        return []  # SN28: full hotkey so its public per-miner served-value record can be matched


def f(x):
    try:
        return float(getattr(x, "tao", x) or 0)
    except Exception:
        try:
            return float(str(x))
        except Exception:
            return 0.0


async def main():
    import bittensor as bt
    out = {"ts": int(time.time()), "nets": {}}
    async with bt.Client("finney") as c:
        out["block"] = await c.block()
        prices = await c.read("alpha_prices")
        extra = auto_nets()
        out["auto_added"] = extra
        for n in NETS + extra:
            try:
                mg = await c.read("metagraph", netuid=n)
            except Exception as e:
                out["nets"][str(n)] = {"err": repr(e)[:120]}
                continue
            g = mg.get
            hks = [str(h) for h in (g("hotkeys") or [])]
            cks = [str(h) for h in (g("coldkeys") or [])]
            em = [f(x) / 1e9 for x in (g("emission") or [])]
            inc = [f(x) for x in (g("incentives") or [])]
            reg = [int(f(x)) for x in (g("block_at_registration") or [])]
            out["nets"][str(n)] = {
                "alpha_tao": f(prices.get(n)), "burn": f(g("burn")), "tempo": int(f(g("tempo") or 360)),
                "immunity_period": int(f(g("immunity_period") or 0)),
                "uids": [[i, hks[i] if n in FULL_HK else hks[i][:12], cks[i][:8] if i < len(cks) else "", reg[i] if i < len(reg) else None,
                          round(em[i], 6) if i < len(em) else 0, round(inc[i], 6) if i < len(inc) else 0]
                         for i in range(len(hks))],
            }
    os.makedirs("stats", exist_ok=True)
    json.dump(out, open("stats/uid_watch.json", "w"))
    print("UIDWATCH", out["block"], {k: len(v.get("uids", [])) for k, v in out["nets"].items()})


asyncio.run(main())
