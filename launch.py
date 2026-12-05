"""Launch-staking re-test: executable prices from the first tradable block, pruned subnets included,
plus owner economics, crowdloans, leases, gamma and baskets at head. Output: out/launch.json"""
import asyncio, json, os, time, traceback
import bittensor as bt
from common import SM, REG_START, LOG, num, retry, q, qb, pool, find_predecessor

WIN_DAYS = int(os.environ.get("WIN_DAYS", "150"))
OFFS = [25, 300, 3600, 7200, 14400, 21600, 36000, 50400, 72000, 100800, 151200, 216000, 324000]
SEM = asyncio.Semaphore(int(os.environ.get("CONC", "3")))


async def head_economics(c, head, netuids, out):
    e = {}
    for k in ("crowdloans", "leases", "subnet_registration_cost", "root_baskets"):
        try:
            v = await c.read(k)
            e[k] = json.loads(json.dumps(v, default=lambda o: getattr(o, "__dict__", str(o))))
        except Exception as ex:  # noqa: BLE001
            e[k] = "ERR " + repr(ex)[:200]
    for k, item in {"owner_cut": SM.SubnetOwnerCut, "rate_limit": SM.NetworkRateLimit, "min_lock": SM.NetworkMinLockCost,
                    "last_lock": SM.NetworkLastLockCost, "lock_interval": SM.NetworkLockReductionInterval,
                    "start_call_delay": SM.StartCallDelay, "gamma_enabled": SM.GammaEnabled, "block_emission": SM.BlockEmission}.items():
        e[k] = await q(c, item, [], head, k)
    per = {}
    for k, item in {"aout": SM.SubnetAlphaOutEmission, "ain": SM.SubnetAlphaInEmission, "tin": SM.SubnetTaoInEmission,
                    "reg": SM.NetworkRegisteredAt, "fe": SM.FirstEmissionBlockNumber, "T": SM.SubnetTAO, "A": SM.SubnetAlphaIn,
                    "gamma_on": SM.SubnetGammaEnabled}.items():
        vals = await qb(c, item, netuids, head, k)
        for n, v in zip(netuids, vals or [None] * len(netuids)):
            per.setdefault(n, {})[k] = v
    for n in netuids:
        try:
            w = await c.read("subnet_emission_weights", netuid=n)
            per[n]["weights"] = json.loads(json.dumps(w, default=lambda o: getattr(o, "__dict__", str(o))))
        except Exception as ex:  # noqa: BLE001
            per[n]["weights"] = "ERR " + repr(ex)[:120]
    e["per_subnet"] = per
    for name, item in (("gamma_spent", SM.GammaSpent), ("gamma_deposits", SM.GammaDeposits), ("services", SM.Services)):
        try:
            rows = await c.query_map(item, block=head)
            rows = list(rows)
            e[name] = {"count": len(rows), "sample": [str(r)[:300] for r in rows[:15]]}
        except Exception as ex:  # noqa: BLE001
            e[name] = "ERR " + repr(ex)[:200]
    out["economics"] = e


async def series(c, inst):
    s0, end = inst["start"], inst["end"]
    pts = {}
    for off in OFFS:
        b = s0 + off
        if b >= end:
            break
        async with SEM:
            pts[off] = await pool(c, inst["netuid"], b)
    inst["pts"] = pts
    if inst["status"] == "pruned":
        from common import full
        async with SEM:
            inst["final"] = await full(c, inst["netuid"], end - 1)


async def body(c, out):
    head = await c.block()
    out["head"] = head
    subs = await c.read("subnets")
    netuids = sorted(s.netuid for s in subs if s.netuid != 0)
    out["netuids"] = netuids
    regs = await qb(c, SM.NetworkRegisteredAt, netuids, head, "regs")
    fes = await qb(c, SM.FirstEmissionBlockNumber, netuids, head, "fes")
    win = head - WIN_DAYS * 7200
    inst = []
    for n, r, f in zip(netuids, regs, fes):
        if r and r > win:
            inst.append({"netuid": n, "reg": r, "start": f, "end": head, "status": "alive"})
        if r and r > win:
            pred = await find_predecessor(c, n, r)
            if pred:
                X, preg, pfe = pred
                if preg and preg > win:
                    inst.append({"netuid": n, "reg": preg, "start": pfe, "end": X, "status": "pruned"})
    out["instances_found"] = len(inst)
    print("instances", len(inst), flush=True)
    await head_economics(c, head, netuids, out)
    print("economics done", flush=True)
    todo = [i for i in inst if i.get("start")]
    out["not_started"] = [i for i in inst if not i.get("start")]
    await asyncio.gather(*[series(c, i) for i in todo])
    out["instances"] = todo


async def main():
    out = {"started": time.strftime("%FT%TZ", time.gmtime())}
    try:
        async with bt.Client("archive") as c:
            await body(c, out)
    except Exception:  # noqa: BLE001
        out["fatal"] = traceback.format_exc()[-1500:]
        print(out["fatal"], flush=True)
    out["log"] = LOG
    out["finished"] = time.strftime("%FT%TZ", time.gmtime())
    os.makedirs("out", exist_ok=True)
    json.dump(out, open("out/launch.json", "w"), default=str)


asyncio.run(main())
