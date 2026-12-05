"""Every pruning since deregistration restarted that can be traced from current netuids:
liquidation value vs price before the event, rank predictability, and real payouts. Output: out/prunes.json"""
import asyncio, json, os, time, traceback
import bittensor as bt
from common import SM, REG_START, DEPLOY, LOG, num, retry, q, qb, full

MAXDEPTH = int(os.environ.get("MAXDEPTH", "3"))
SEM = asyncio.Semaphore(int(os.environ.get("CONC", "3")))
LAGS = [1, 7200, 21600, 50400]


async def find_pred(c, n, reg):
    async def alive(b):
        v = await c.at(b)
        a, r = await asyncio.gather(v.query(SM.NetworksAdded, [n]), v.query(SM.NetworkRegisteredAt, [n]))
        a, r = num(a), num(r)
        return bool(a) and r not in (None, 0, reg), r
    lo = preg = None
    for back in (200, 3000, 20000, 60000):
        if reg - back < 1:
            break
        res = await retry(lambda: alive(reg - back), f"alive {n} {reg-back}")
        if res is None:
            return None
        if res[0]:
            lo, preg = reg - back, res[1]
            break
    if lo is None:
        return None
    hi = reg
    while hi - lo > 1:
        mid = (lo + hi) // 2
        res = await retry(lambda: alive(mid), f"alive {n} {mid}")
        if res is None:
            return None
        lo, hi = (mid, hi) if res[0] else (lo, mid)
    return hi, preg


def liq(s, pred_reg, X):
    try:
        T, A, Pr, S = s["T"], s["A"], s.get("Pr") or 0, s.get("S")
        est = False
        if not S:
            S, est = (s.get("O") or 0) - Pr, True
        if X < DEPLOY:
            denom, rule = S + Pr, "pre415"
        elif pred_reg <= DEPLOY:
            denom, rule = S + Pr, "legacy"
        else:
            denom, rule = S + Pr + A, "new"
        L = T / denom
        p = T / A
        return {"L": L, "p": p, "ratio": L / p, "rule": rule, "S_estimated": est}
    except Exception as e:  # noqa: BLE001
        return {"err": repr(e)[:120]}


async def rank_at(c, block, target, maxn=160):
    keys = list(range(1, maxn + 1))
    mps = await qb(c, SM.SubnetMovingPrice, keys, block, "mp batch")
    regs = await qb(c, SM.NetworkRegisteredAt, keys, block, "reg batch")
    added = await qb(c, SM.NetworksAdded, keys, block, "added batch")
    imm = await q(c, SM.NetworkImmunityPeriod, [], block, "imm") if hasattr(SM, "NetworkImmunityPeriod") else None
    if not (mps and regs and added):
        return None
    cands = []
    for n, mp, r, a in zip(keys, mps, regs, added):
        if not a or mp is None or r is None:
            continue
        if imm and block < r + imm:
            continue
        cands.append((mp, n))
    cands.sort()
    order = [n for _, n in cands]
    return {"rank": (order.index(target) + 1) if target in order else None, "n_candidates": len(order),
            "lowest5": cands[:5], "immunity": imm}


async def event_detail(c, ev):
    n, X, preg = ev["netuid"], ev["X"], ev["pred_reg"]
    snaps = {}
    for lag in LAGS:
        b = X - lag
        if b <= preg + 100:
            continue
        async with SEM:
            s = await full(c, n, b)
        if s:
            s["calc"] = liq(s, preg, X)
        snaps[lag] = s
    ev["snaps"] = snaps
    async with SEM:
        ev["rank_7d"] = await rank_at(c, X - 50400, n) if X - 50400 > preg else None
        ev["rank_1"] = await rank_at(c, X - 1, n)


async def validate(c, ev):
    n, X = ev["netuid"], ev["X"]
    L = ((ev.get("snaps") or {}).get(1) or {}).get("calc", {}).get("L")
    out = []
    try:
        v1 = await c.at(X - 1)
        mg = await v1.read("metagraph", netuid=n)
        hk, ck, st = mg.get("hotkeys") or [], mg.get("coldkeys") or [], [int(x) for x in (mg.get("alpha_stake") or [])]
        idx = sorted(range(len(st)), key=lambda i: -st[i])[:6]
        for i in idx:
            try:
                stake = num(await v1.read("stake", coldkey_ss58=ck[i], hotkey_ss58=hk[i], netuid=n))
                b0 = num(await v1.read("balance", coldkey_ss58=ck[i]))
                after = {}
                for d in (300, 1200, 3600):
                    v2 = await c.at(X + d)
                    after[d] = num(await v2.read("balance", coldkey_ss58=ck[i]))
                out.append({"hotkey": hk[i], "coldkey": ck[i], "stake": stake, "bal_before": b0, "after": after,
                            "predicted": stake * L if (isinstance(stake, (int, float)) and L) else None})
            except Exception as e:  # noqa: BLE001
                out.append({"err": repr(e)[:200]})
    except Exception as e:  # noqa: BLE001
        out.append({"err": repr(e)[:200]})
    ev["validation"] = out


async def body(c, out):
    head = await c.block()
    out["head"] = head
    subs = await c.read("subnets")
    netuids = sorted(s.netuid for s in subs if s.netuid != 0)
    regs = await qb(c, SM.NetworkRegisteredAt, netuids, head, "regs")
    events = []
    out["events"] = events

    async def chain(n, reg):
        cur, depth = reg, 0
        while cur and cur > REG_START and depth < MAXDEPTH:
            async with SEM:
                pred = await find_pred(c, n, cur)
            if not pred:
                break
            X, preg = pred
            events.append({"netuid": n, "X": X, "pred_reg": preg, "next_reg": cur})
            cur, depth = preg, depth + 1
    await asyncio.gather(*[chain(n, r) for n, r in zip(netuids, regs) if r])
    events.sort(key=lambda e: e["X"])
    print("events", len(events), flush=True)
    await asyncio.gather(*[event_detail(c, ev) for ev in events])
    for ev in sorted(events, key=lambda e: -e["X"])[:3]:
        await validate(c, ev)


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
    json.dump(out, open("out/prunes.json", "w"), default=str)


asyncio.run(main())
