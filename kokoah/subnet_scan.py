"""Scan every Bittensor subnet: what miners earn, how many share it, and what entry costs (registration burn, collateral).
Run in CI after stats_fetch.py (no keys). Writes stats/subnet_scan.json and prints one line per subnet."""
import asyncio
import json
import statistics

BLOCKS_PER_DAY = 7200


def f(x):
    try:
        return float(getattr(x, "tao", x) or 0)
    except Exception:
        try:
            return float(str(x))
        except Exception:
            return 0.0


def tao_usd():
    try:
        return float(json.load(open("stats/coingecko.json"))["bittensor"]["usd"])
    except Exception:
        return None


async def one(c, sem, n, px, usd, block):
    async with sem:
        try:
            mg = await c.read("metagraph", netuid=n)
        except Exception as e:
            return {"netuid": n, "err": repr(e)[:120]}
    g = mg.get
    em = [f(x) / 1e9 for x in (g("emission") or [])]          # alpha per tempo (rao -> alpha)
    inc = [f(x) for x in (g("incentives") or [])]
    reg = [int(f(x)) for x in (g("block_at_registration") or [])]
    tempo = int(f(g("tempo") or 360)) or 360
    ip = int(f(g("immunity_period") or 0))
    nu = len(em)
    hks = [str(h) for h in (g("hotkeys") or [])]
    owner = str(g("owner_hotkey") or "")
    paid = [i for i in range(nu) if i < len(inc) and inc[i] > 0]
    owner_paid = [i for i in paid if i < len(hks) and hks[i] == owner]
    paid = [i for i in paid if i not in owner_paid]
    miners = [em[i] for i in paid]
    per_day = BLOCKS_PER_DAY / (tempo + 1)
    a_usd = px * usd if (px is not None and usd) else None
    to_usd = (lambda a: round(a * per_day * a_usd, 2)) if a_usd else (lambda a: None)
    imm = [block - reg[i] < ip for i in range(nu)] if len(reg) == nu else [False] * nu
    out = {
        "netuid": n, "name": str(g("name") or "")[:30], "symbol": str(g("symbol") or "")[:6],
        "alpha_tao": px, "tempo": tempo, "num_uids": nu, "max_uids": str(g("max_uids")),
        "miners_paid": len(miners),
        "miner_usd_day": to_usd(sum(miners)),
        "top_miner_usd_day": to_usd(max(miners)) if miners else 0,
        "median_paid_miner_usd_day": to_usd(statistics.median(miners)) if miners else 0,
        "owner_burn_usd_day": to_usd(sum(em[i] for i in owner_paid)) if owner_paid else 0,
        "miners_usd_list": sorted([to_usd(em[i]) for i in paid], reverse=True)[:12],
        "zero_nonimmune": sum(1 for i in range(nu) if em[i] == 0 and not imm[i]),
        "burn_tao": f(g("burn")) / 1e9 if f(g("burn")) > 1000 else f(g("burn")),
        "registration_allowed": str(g("registration_allowed")),
        "net_reg_days": round((block - int(f(g("network_registered_at") or block))) / 7200, 1),
        "pool_tao_in": f(g("tao_in")) / 1e9 if g("tao_in") is not None else None,
    }
    # --- extra detail: who is paid, how old, how concentrated, what the subnet says it does
    cks = [str(x) for x in (g("coldkeys") or [])]
    age = [round((block - reg[i]) / 7200, 2) if len(reg) == nu else None for i in range(nu)]
    paid_detail = sorted([(to_usd(em[i]), age[i], (cks[i][:6] if i < len(cks) else "")) for i in paid],
                         key=lambda t: -(t[0] or 0))
    out["paid_detail"] = paid_detail[:260]
    vals = sorted([t[0] or 0 for t in paid_detail])
    if vals:
        out["p25"] = vals[len(vals) // 4]
        out["p75"] = vals[(3 * len(vals)) // 4]
    by_ck = {}
    for v, a, ck in paid_detail:
        d = by_ck.setdefault(ck, [0, 0.0]); d[0] += 1; d[1] += (v or 0)
    tot = sum(d[1] for d in by_ck.values()) or 1
    top = sorted(by_ck.items(), key=lambda kv: -kv[1][1])[:5]
    out["paid_coldkeys"] = len(by_ck)
    out["top_coldkeys"] = [(ck, d[0], round(d[1], 1), round(d[1] / tot, 3)) for ck, d in top]
    out["immune_now"] = sum(imm)
    out["immunity_days"] = round(ip / 7200, 2)
    new = [t[0] or 0 for t in paid_detail if t[1] is not None and t[1] < 3]
    out["new_paid_lt3d"] = (len(new), round(statistics.median(new), 2) if new else 0)
    out["burn_usd"] = round(out["burn_tao"] * usd, 2) if usd else None
    try:
        idn = g("identity")
        idn = idn if isinstance(idn, dict) else getattr(idn, "__dict__", {}) or {}
        out["id"] = {k: str(idn.get(k))[:220] for k in ("subnet_name", "github_repo", "subnet_url", "description", "additional") if idn.get(k)}
    except Exception as e:
        out["id_err"] = repr(e)[:80]
    for k in ("collateral_min", "collateral_locked", "collateral_earned"):
        v = g(k)
        if v is not None:
            vals = v if isinstance(v, (list, tuple)) else [v]
            out[k] = round(sum(f(x) for x in vals) / 1e9, 4) if isinstance(v, (list, tuple)) else round(f(v) / 1e9, 4)
    return out


async def main():
    import bittensor as bt
    usd = tao_usd()
    async with bt.Client("finney") as c:
        block = await c.block()
        prices = await c.read("alpha_prices")
        nets = sorted(int(k) for k in prices.keys())
        sem = asyncio.Semaphore(8)
        rows = await asyncio.gather(*[one(c, sem, n, f(prices.get(n)), usd, block) for n in nets if n != 0])
        ok = [r for r in rows if "err" not in r]
        ok.sort(key=lambda r: -(r.get("median_paid_miner_usd_day") or 0))
        for r in ok[:40]:  # collateral settings for the most lucrative ones
            try:
                hp = await c.read("subnet_hyperparameters", netuid=r["netuid"])
                hp = hp if isinstance(hp, dict) else getattr(hp, "__dict__", {})
                for k in ("collateral_lock_share", "collateral_drain_ratio", "min_burn", "max_burn", "immunity_period"):
                    if k in hp:
                        r["hp_" + k] = str(hp[k])
            except Exception as e:
                r["hp_err"] = repr(e)[:100]
    json.dump({"block": block, "tao_usd": usd, "rows": rows}, open("stats/subnet_scan.json", "w"), default=str)
    for r in ok:
        print("SN", json.dumps({k: v for k, v in r.items() if k != "paid_detail"}, default=str))
    print("SCAN done", len(ok), "ok of", len(rows))


asyncio.run(main())
