"""Backtest: staking into newly launched subnets.
For each subnet registered in the last N days, read daily archive snapshots and record
alpha price (pool spot), validator-side alpha stake, and the last tempo's alpha dividends.
Output: out/stakebt.json"""
import asyncio
import json
import os
import time
import traceback

import bittensor as bt

DAYS = int(os.environ.get("DAYS", "60"))
MAX_AGE = int(os.environ.get("MAX_AGE", "150"))
SEM = asyncio.Semaphore(6)


def lite(mg):
    hk = mg.get("hotkeys") or []
    st = [int(x) for x in (mg.get("alpha_stake") or [])]
    perm = mg.get("validator_permit") or [False] * len(hk)
    div = {h: int(v) for h, v in (mg.get("alpha_dividends_per_hotkey") or [])}
    tdiv = {h: int(v) for h, v in (mg.get("tao_dividends_per_hotkey") or [])}
    idx = [i for i in range(len(hk)) if i < len(perm) and perm[i]] or [i for i in range(len(st)) if st[i] > 0]
    return {
        "tao_in": int(mg.get("tao_in") or 0),
        "alpha_in": int(mg.get("alpha_in") or 0),
        "alpha_out": int(mg.get("alpha_out") or 0),
        "tempo": int(mg.get("tempo") or 360),
        "alpha_out_emission": int(mg.get("alpha_out_emission") or 0),
        "tao_in_emission": int(mg.get("tao_in_emission") or 0),
        "subnet_emission": int(mg.get("subnet_emission") or 0),
        "v_stake": sum(st[i] for i in idx),
        "v_div": sum(div.get(hk[i], 0) for i in idx),
        "v_tdiv": sum(tdiv.get(hk[i], 0) for i in idx),
        "n_val": len(idx),
        "top": sorted(((st[i], div.get(hk[i], 0), hk[i]) for i in idx), reverse=True)[:5],
    }


async def snap(c, netuid, block):
    async with SEM:
        err = None
        for i in range(4):
            try:
                s = await c.at(block)
                mg = await s.read("metagraph", netuid=netuid)
                return lite(mg or {})
            except Exception as e:
                err = repr(e)[:200]
                await asyncio.sleep(2 * (i + 1))
        return {"error": err}


async def main():
    os.makedirs("out", exist_ok=True)
    out = {"started": time.time(), "subnets": {}}
    async with bt.Client("archive") as c:
        head = await c.block()
        out["head"] = head
        targets = [tuple(int(x) for x in t.split(":")) for t in os.environ.get("TARGETS", "").split(",") if t]
        subs = [] if targets else await c.read("subnets")
        for s in subs:
            n = getattr(s, "netuid", None)
            if not n:
                continue
            try:
                mg = await c.read("metagraph", netuid=n)
                reg = int(mg.get("network_registered_at") or 0)
            except Exception:
                continue
            age = (head - reg) * 12 / 86400
            if 1.0 <= age <= MAX_AGE:
                targets.append((n, reg))
        print("targets", targets, flush=True)
        jobs = []
        for n, reg in targets:
            sample = [int(x) for x in os.environ.get("SAMPLE_DAYS", "").split(",") if x] or list(range(DAYS))
            blocks = [reg + 3600 + k * 7200 for k in sample if reg + 3600 + k * 7200 < head]
            blocks.append(head)
            out["subnets"][str(n)] = {"registered": reg, "series": []}
            for b in blocks:
                jobs.append((n, b))

        async def run(n, b):
            r = await snap(c, n, b)
            r["block"] = b
            out["subnets"][str(n)]["series"].append(r)

        await asyncio.gather(*(run(n, b) for n, b in jobs))
    for v in out["subnets"].values():
        v["series"].sort(key=lambda r: r["block"])
    out["finished"] = time.time()
    json.dump(out, open("out/stakebt.json", "w"))
    print("done", len(jobs), flush=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception:
        os.makedirs("out", exist_ok=True)
        json.dump({"error": traceback.format_exc()}, open("out/stakebt.json", "w"))
        raise
