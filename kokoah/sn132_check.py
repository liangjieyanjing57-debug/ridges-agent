"""Read-only SN132 (kitani) check: what each miner actually earns on chain right now, joined with the
public capacity roster (units, role, model). Public data only; no keys are involved.

Output: stats/sn132.json and one "SN132CHECK" line on stdout.
"""
import asyncio
import json
import os
import urllib.request

NETUID = 132
CAP_URL = "https://subnet.kitani.ai/v1/subnet/leaderboard?view=capacity"
LB_URL = "https://subnet.kitani.ai/v1/subnet/leaderboard"
OUR_HK = "5DATfSrDnp77cspcegyk9WpxbC5mxJUMUBPLbhMWZqBBJR9k"


def f(x):
    try:
        return float(getattr(x, "tao", x) or 0)
    except Exception:
        try:
            return float(str(x).replace("τ", "").replace("α", "").strip() or 0)
        except Exception:
            return 0.0


def get_json(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except Exception as e:
        return {"_error": repr(e)[:300]}


def walk_units(obj, out, ctx=None):
    """Collect {hotkey: [(model, tier, role, units)]} from the roster JSON, whatever its exact nesting."""
    ctx = dict(ctx or {})
    if isinstance(obj, dict):
        for k in ("model", "tier", "role"):
            if isinstance(obj.get(k), str):
                ctx[k] = obj[k]
        hk = obj.get("hotkey") or obj.get("hotkey_ss58") or obj.get("miner_hotkey")
        if isinstance(hk, str) and hk.startswith("5") and "units" in obj:
            out.setdefault(hk, []).append({"model": ctx.get("model"), "tier": ctx.get("tier"),
                                           "role": obj.get("role", ctx.get("role")), "units": obj.get("units")})
        for v in obj.values():
            walk_units(v, out, ctx)
    elif isinstance(obj, list):
        for v in obj:
            walk_units(v, out, ctx)


async def main():
    import bittensor as bt
    res = {}
    async with bt.Client("finney") as c:
        block = await c.block()
        res["block"] = block
        prices = await c.read("alpha_prices")
        p = f(prices.get(NETUID))
        tao_usd = 0.0
        try:
            tao_usd = float(json.load(open("stats/coingecko.json"))["bittensor"]["usd"])
        except Exception as e:
            res["cg_err"] = repr(e)[:200]
        res["alpha_price_tao"] = p
        res["tao_usd"] = tao_usd
        mg = await c.read("metagraph", netuid=NETUID)
        hks = [str(h) for h in mg.get("hotkeys") or []]
        cks = [str(h) for h in mg.get("coldkeys") or []]
        em = [f(x) for x in mg.get("emission") or []]
        inc = [f(x) for x in mg.get("incentives") or []]
        reg = [int(f(x)) for x in mg.get("block_at_registration") or []]
        vp = mg.get("validator_permit") or [False] * len(hks)
        try:
            res["burn_tao"] = f(await c.read("burn", netuid=NETUID))
        except Exception as e:
            res["burn_err"] = repr(e)[:200]

    cap = get_json(CAP_URL)
    lb = get_json(LB_URL)
    units = {}
    walk_units(cap, units)
    rows = []
    for i, h in enumerate(hks):
        usd = em[i] * 20 * p * tao_usd if em else 0
        tao_day = em[i] * 20 * p if em else 0
        rows.append({"uid": i, "hk": h, "ck": cks[i][:8], "age_h": round((block - reg[i]) * 12 / 3600, 1),
                     "inc": round(inc[i], 5) if inc else None, "alpha_tempo": round(em[i], 4) if em else None,
                     "usd_day": round(usd, 2), "tao_day": round(tao_day, 4), "vali": bool(vp[i]) if i < len(vp) else False,
                     "roster": units.get(h), "ours": h == OUR_HK})
    paid = [r for r in rows if (r["alpha_tempo"] or 0) > 0 and not r["vali"]]
    paid.sort(key=lambda r: -r["tao_day"])
    res["vali_alpha_tempo"] = round(sum(r["alpha_tempo"] or 0 for r in rows if r["vali"]), 3)
    res["owner_like"] = [{"uid": r["uid"], "alpha_tempo": r["alpha_tempo"]} for r in rows
                         if r["vali"] and (r["alpha_tempo"] or 0) > 0][:10]
    res["miners_paid"] = len(paid)
    res["miner_usd_day_total"] = round(sum(r["usd_day"] for r in paid), 2)
    res["miner_tao_day_total"] = round(sum(r["tao_day"] for r in paid), 4)
    res["paid"] = paid
    res["roster_hotkeys"] = len(units)
    res["roster_not_on_chain_paid"] = [h[:10] for h in units if h not in {r["hk"] for r in paid}]
    res["newest_regs"] = sorted(({"uid": r["uid"], "age_h": r["age_h"], "usd_day": r["usd_day"], "alpha_tempo": r["alpha_tempo"],
                                  "roster": r["roster"]} for r in rows if not r["vali"]),
                                key=lambda r: r["age_h"])[:15]
    res["cap_error"] = cap.get("_error") if isinstance(cap, dict) else None
    os.makedirs("stats", exist_ok=True)
    with open("stats/sn132.json", "w") as fh:
        json.dump({"summary": res, "capacity": cap, "leaderboard": lb}, fh)
    print("SN132CHECK", json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
