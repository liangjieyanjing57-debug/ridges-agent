"""Head-only economics: subnet owner income vs registration cost, crowdloans, leases, gamma, baskets. Output: out/econ.json"""
import asyncio, json, os, time, traceback
import bittensor as bt
from common import SM, LOG, num, q, qb


def plain(v):
    return json.loads(json.dumps(v, default=lambda o: getattr(o, "__dict__", str(o))))


async def body(c, out):
    head = await c.block()
    out["head"] = head
    subs = await c.read("subnets")
    netuids = sorted(s.netuid for s in subs if s.netuid != 0)
    e = {}
    for k in ("crowdloans", "leases", "subnet_registration_cost", "root_baskets", "alpha_prices"):
        try:
            e[k] = plain(await c.read(k))
        except Exception as ex:  # noqa: BLE001
            e[k] = "ERR " + repr(ex)[:200]
    for k, item in {"owner_cut": SM.SubnetOwnerCut, "rate_limit": SM.NetworkRateLimit, "min_lock": SM.NetworkMinLockCost,
                    "last_lock": SM.NetworkLastLockCost, "lock_interval": SM.NetworkLockReductionInterval,
                    "start_call_delay": SM.StartCallDelay, "gamma_enabled": SM.GammaEnabled, "block_emission": SM.BlockEmission}.items():
        e[k] = await q(c, item, [], head, k)
    per = {}
    for k, item in {"aout": SM.SubnetAlphaOutEmission, "ain": SM.SubnetAlphaInEmission, "tin": SM.SubnetTaoInEmission,
                    "reg": SM.NetworkRegisteredAt, "fe": SM.FirstEmissionBlockNumber, "T": SM.SubnetTAO, "A": SM.SubnetAlphaIn,
                    "gamma_on": SM.SubnetGammaEnabled, "pending_owner": SM.PendingOwnerCut}.items():
        vals = await qb(c, item, netuids, head, k)
        for n, v in zip(netuids, vals or [None] * len(netuids)):
            per.setdefault(n, {})[k] = v
    for n in netuids:
        try:
            per[n]["weights"] = plain(await c.read("subnet_emission_weights", netuid=n))
        except Exception as ex:  # noqa: BLE001
            per[n]["weights"] = "ERR " + repr(ex)[:120]
    e["per_subnet"] = per
    leases = e.get("leases")
    if isinstance(leases, list):
        for L in leases[:60]:
            lid = L.get("lease_id") if isinstance(L, dict) else None
            if lid is not None:
                try:
                    L["detail"] = plain(await c.read("lease", lease_id=lid))
                except Exception as ex:  # noqa: BLE001
                    L["detail"] = "ERR " + repr(ex)[:100]
    cls = e.get("crowdloans")
    if isinstance(cls, list):
        for cl in cls[-40:]:
            cid = cl.get("id") if isinstance(cl, dict) else None
            if cid is not None:
                try:
                    cl["detail"] = plain(await c.read("crowdloan", crowdloan_id=cid))
                except Exception as ex:  # noqa: BLE001
                    cl["detail"] = "ERR " + repr(ex)[:100]
    for name, item in (("gamma_spent", SM.GammaSpent), ("gamma_deposits", SM.GammaDeposits), ("services", SM.Services)):
        try:
            rows = list(await c.query_map(item, block=head))
            e[name] = {"count": len(rows), "sample": [str(r)[:300] for r in rows[:20]]}
        except Exception as ex:  # noqa: BLE001
            e[name] = "ERR " + repr(ex)[:200]
    out["economics"] = e


async def main():
    out = {"started": time.strftime("%FT%TZ", time.gmtime())}
    try:
        async with bt.Client("finney") as c:
            await body(c, out)
    except Exception:  # noqa: BLE001
        out["fatal"] = traceback.format_exc()[-1500:]
        print(out["fatal"], flush=True)
    out["log"] = LOG
    os.makedirs("out", exist_ok=True)
    json.dump(out, open("out/econ.json", "w"), default=str)


asyncio.run(main())
