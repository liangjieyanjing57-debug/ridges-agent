"""Check the subnet-dissolution payout against the market price.

When a subnet is pruned, its pool TAO is paid to alpha stakers pro rata. For subnets registered
before TaoInRefundDeploymentBlock the denominator leaves out the pool's own alpha (alpha_in), so the
payout per staked alpha can be above the spot price. This script measures that gap now (for the
subnets next in line to be pruned) and just before past prunings, and checks real payouts.
Output: out/dissolve.json
"""
import asyncio
import json
import os
import time
import traceback

import bittensor as bt
from bittensor._generated import storage as st

SM = st.SubtensorModule
LOOKBACK_DAYS = int(os.environ.get("LOOKBACK_DAYS", "45"))
MAX_EVENTS = int(os.environ.get("MAX_EVENTS", "14"))
VALIDATE = int(os.environ.get("VALIDATE", "4"))
LOG = []


def num(x):
    """Plain number from whatever the decoder returns (rao ints, Balance objects, fixed-point dicts)."""
    if x is None:
        return None
    if isinstance(x, bool):
        return int(x)
    if isinstance(x, (int, float)):
        return x
    for a in ("rao", "value"):
        if hasattr(x, a):
            try:
                return int(getattr(x, a))
            except Exception:
                pass
    if isinstance(x, dict):
        if "bits" in x:
            return {"bits": int(x["bits"])}
        for k in ("rao", "value"):
            if k in x:
                return int(x[k])
    try:
        return int(x)
    except Exception:
        return str(x)


async def retry(coro_fn, what, tries=7):
    for i in range(tries):
        try:
            return await coro_fn()
        except Exception as e:  # noqa: BLE001
            msg = repr(e)[:300]
            if i == tries - 1:
                LOG.append({"what": what, "error": msg})
                return e
            wait = 45 if ("rate" in msg.lower() or "budget" in msg.lower() or "policy" in msg.lower()) else 4 * (i + 1)
            await asyncio.sleep(wait)


async def subnet_state(view, n):
    items = {
        "tao_in": (SM.SubnetTAO, [n]),
        "alpha_in": (SM.SubnetAlphaIn, [n]),
        "alpha_out": (SM.SubnetAlphaOut, [n]),
        "protocol_alpha": (SM.SubnetProtocolAlpha, [n]),
        "staked": (SM.TotalAlphaStaked, [n]),
        "registered_at": (SM.NetworkRegisteredAt, [n]),
        "moving_price": (SM.SubnetMovingPrice, [n]),
        "added": (SM.NetworksAdded, [n]),
        "res_tao": (st.Swap.BalancerTaoReservoir, [n]),
        "res_alpha": (st.Swap.BalancerAlphaReservoir, [n]),
        "alpha_burned": (st.AlphaAssets.AlphaBurned, [n]),
        "owner_cut_accrued": (SM.SubnetOwnerCutAccrued, [n]) if hasattr(SM, "SubnetOwnerCutAccrued") else None,
    }
    out = {}
    keys = [k for k, v in items.items() if v is not None]
    res = await asyncio.gather(*[view.query(items[k][0], items[k][1]) for k in keys], return_exceptions=True)
    for k, v in zip(keys, res):
        out[k] = ("ERR " + repr(v)[:120]) if isinstance(v, Exception) else num(v)
    try:
        p = await view.read("alpha_price", netuid=n)
        out["spot"] = float(p.tao) if hasattr(p, "tao") else float(p)
    except Exception as e:  # noqa: BLE001
        out["spot_err"] = repr(e)[:150]
    return out


def payout_ratio(s, deploy_block, new_rule_active):
    """Payout per staked alpha at dissolution divided by spot price."""
    try:
        T = s["tao_in"] + (s.get("res_tao") or 0)
        A = s["alpha_in"]
        Pr = s.get("protocol_alpha") or 0
        S = s["staked"]
        legacy = (not new_rule_active) or (s["registered_at"] <= deploy_block)
        denom = Pr + S + (0 if legacy else A + (s.get("res_alpha") or 0))
        per_alpha = T / denom
        spot = s.get("spot") or (s["tao_in"] / A)
        return {"legacy": legacy, "payout_per_alpha": per_alpha, "spot": spot, "ratio": per_alpha / spot,
                "A_over_PrS": A / (Pr + S) if (Pr + S) else None}
    except Exception as e:  # noqa: BLE001
        return {"err": repr(e)[:150]}


async def main():
    out = {"started": time.strftime("%FT%TZ", time.gmtime())}
    try:
        async with bt.Client("finney") as c, bt.Client("archive") as ca:
            await body(c, ca, out)
    except Exception:  # noqa: BLE001
        out["fatal"] = traceback.format_exc()[-1500:]
        print(out["fatal"], flush=True)
    out["log"] = LOG
    os.makedirs("out", exist_ok=True)
    with open("out/dissolve.json", "w") as f:
        json.dump(out, f, default=str)


async def body(c, ca, out):
    head = await c.block()
    out["head"] = head
    view = await c.at(head)
    g = {}
    for k, item in {"deploy_block": SM.TaoInRefundDeploymentBlock, "reg_start_block": SM.NetworkRegistrationStartBlock,
                    "immunity": SM.NetworkImmunityPeriod, "subnet_limit": SM.SubnetLimit,
                    "cleanup_queue": SM.DissolveCleanupQueue, "reg_queue": SM.NetworkRegistrationQueue}.items():
        try:
            v = await view.query(item)
            g[k] = num(v) if not isinstance(v, (list, tuple)) else [str(x)[:200] for x in v]
        except Exception as e:  # noqa: BLE001
            g[k] = "ERR " + repr(e)[:150]
    for k in ("subnet_registration_cost", "subnet_tao_flows"):
        try:
            v = await view.read(k)
            g[k] = float(v.tao) if hasattr(v, "tao") else (v if isinstance(v, (int, float)) else str(v)[:3000])
        except Exception as e:  # noqa: BLE001
            g[k] = "ERR " + repr(e)[:150]
    out["globals"] = g
    deploy = g["deploy_block"] if isinstance(g["deploy_block"], int) else 0
    immunity = g["immunity"] if isinstance(g["immunity"], int) else 0
    print("globals", g, flush=True)

    # ---- current state of every subnet
    subs = await c.read("subnets")
    netuids = sorted(s.netuid for s in subs if s.netuid != 0)
    cur = {}
    sem = asyncio.Semaphore(8)

    async def one(n):
        async with sem:
            cur[n] = await retry(lambda: subnet_state(view, n), f"cur {n}")
    await asyncio.gather(*[one(n) for n in netuids])
    rows = []
    for n, s in cur.items():
        if isinstance(s, Exception):
            continue
        mp = s.get("moving_price")
        mpf = (mp["bits"] / 2**32) if isinstance(mp, dict) else None
        s["moving_price_f"] = mpf
        s["immune"] = head < (s["registered_at"] or 0) + immunity
        s["calc"] = payout_ratio(s, deploy, deploy > 0)
        rows.append((mpf if mpf is not None else 9e9, n))
    rows.sort()
    out["current"] = {str(n): cur[n] for n in netuids if not isinstance(cur[n], Exception)}
    cand = [n for _, n in rows if not cur[n]["immune"]][:8]
    out["candidates"] = cand
    quotes = {}
    for n in cand[:5]:
        quotes[n] = {}
        for amt in (0.4, 4.0, 40.0):
            try:
                q = await view.read("quote_stake", netuid=n, amount_tao=amt)
                quotes[n][amt] = q if isinstance(q, (dict, list, int, float, str)) else (vars(q) if hasattr(q, "__dict__") else str(q))
            except Exception as e:  # noqa: BLE001
                quotes[n][amt] = "ERR " + repr(e)[:150]
    out["quotes"] = json.loads(json.dumps(quotes, default=str))
    print("candidates", cand, flush=True)
    for n in cand:
        print(n, cur[n]["calc"], flush=True)

    # ---- past prunings (archive)
    recent = sorted(((cur[n]["registered_at"], n) for n in netuids if not isinstance(cur[n], Exception)
                     and cur[n]["registered_at"] and cur[n]["registered_at"] > head - LOOKBACK_DAYS * 7200), reverse=True)
    out["recent_registrations"] = [[r, n] for r, n in recent]
    events = []
    out["events"] = events
    for R, n in recent[:MAX_EVENTS]:
        ev = {"netuid": n, "new_reg": R}
        try:
            async def probe(b):
                v = await ca.at(b)
                a, r = await asyncio.gather(v.query(SM.NetworksAdded, [n]), v.query(SM.NetworkRegisteredAt, [n]))
                return bool(a) and int(num(r) or 0) != R, int(num(r) or 0)

            lo = R - 40000
            ok, old_reg = await retry(lambda: probe(lo), f"probe lo {n}")
            if not ok:
                lo = R - 150000
                ok, old_reg = await retry(lambda: probe(lo), f"probe lo2 {n}")
            if not ok:
                ev["note"] = "no previous occupant found (fresh netuid or long gap)"
                events.append(ev)
                continue
            hi = R
            while hi - lo > 1:
                mid = (lo + hi) // 2
                ok_mid, _ = await retry(lambda: probe(mid), f"probe {n}")
                if ok_mid:
                    lo = mid
                else:
                    hi = mid
            X = hi  # first block where the old subnet is gone
            ev["dissolved_at"] = X
            ev["old_registered_at"] = old_reg
            try:
                bi = await ca.read("block_info", block=X)
                ev["block_X_extrinsics"] = [str(e)[:160] for e in (bi.get("extrinsics") if isinstance(bi, dict) else getattr(bi, "extrinsics", []))][:20]
            except Exception as e:  # noqa: BLE001
                ev["block_info_err"] = repr(e)[:150]
            vdep = await retry(lambda: ca.at(X - 1), f"view {n}")
            dep_then = num(await vdep.query(SM.TaoInRefundDeploymentBlock))
            ev["deploy_block_then"] = dep_then
            snaps = {}
            for lag in (1, 7200, 36000):
                b = X - lag
                v = await retry(lambda: ca.at(b), f"view {n} {lag}")
                s = await retry(lambda: subnet_state(v, n), f"snap {n} {lag}")
                if isinstance(s, Exception):
                    snaps[lag] = {"err": repr(s)[:150]}
                    continue
                s["calc"] = payout_ratio(s, dep_then or 0, bool(dep_then))
                snaps[lag] = s
            ev["snaps"] = snaps
            print("event", n, X, {k: v.get("calc") for k, v in snaps.items()}, flush=True)
            # validate with real balances for a few big stakers
            if len(events) < VALIDATE and "calc" in snaps.get(1, {}):
                v1 = await ca.at(X - 1)
                neu = await retry(lambda: v1.read("neurons", netuid=n, lite=True), f"neurons {n}")
                checks = []
                if not isinstance(neu, Exception):
                    lst = neu if isinstance(neu, list) else getattr(neu, "neurons", [])
                    def stake_of(x):
                        for a in ("alpha_stake", "stake", "total_stake"):
                            if hasattr(x, a):
                                return num(getattr(x, a))
                        return 0
                    lst = sorted(lst, key=lambda x: (stake_of(x) or 0) if isinstance(stake_of(x), (int, float)) else 0, reverse=True)[:3]
                    pa = snaps[1]["calc"].get("payout_per_alpha")
                    for nn in lst:
                        hk, ck = str(getattr(nn, "hotkey", "")), str(getattr(nn, "coldkey", ""))
                        try:
                            stk = num(await v1.read("stake", coldkey_ss58=ck, hotkey_ss58=hk, netuid=n))
                            bal0 = num(await v1.read("balance", coldkey_ss58=ck))
                            after = {}
                            for k2 in (50, 300, 1200):
                                v2 = await ca.at(X + k2)
                                after[k2] = num(await v2.read("balance", coldkey_ss58=ck))
                                q = await v2.query(SM.DissolveCleanupQueue)
                                after[f"queue_{k2}"] = [str(x) for x in q] if q else []
                            checks.append({"hotkey": hk, "coldkey": ck, "stake_alpha": stk, "bal_before": bal0,
                                           "bal_after": after, "predicted_payout": (stk * pa) if isinstance(stk, (int, float)) and pa else None})
                        except Exception as e:  # noqa: BLE001
                            checks.append({"hotkey": hk, "err": repr(e)[:200]})
                ev["validation"] = checks
        except Exception as e:  # noqa: BLE001
            ev["error"] = traceback.format_exc()[-600:]
        events.append(ev)
    out["finished"] = time.strftime("%FT%TZ", time.gmtime())


if __name__ == "__main__":
    asyncio.run(main())
