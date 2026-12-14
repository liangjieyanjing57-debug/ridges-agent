"""SN5 Hone snapshot for a go/no-go check: per-UID pay, age, coldkey, and registration/pruning parameters. Public data only."""
import asyncio, json, os
os.makedirs("stats/cand3", exist_ok=True)
def f(x):
    try: return float(getattr(x, "tao", x) or 0)
    except Exception:
        try: return float(str(x))
        except Exception: return 0.0
async def main():
    import bittensor as bt
    async with bt.Client("finney") as c:
        prices = await c.read("alpha_prices")
        try:
            p = await c.read("tao_usd_price"); usd = p.get("feed_usd") or p.get("accepted_usd")
        except Exception:
            usd = None
        m = await c.read("metagraph", netuid=5)
        g = m.get
        n = len(g("hotkeys") or [])
        tempo = f(g("tempo")) or 360
        px = f(prices.get(5))
        per_day = 7200 / (tempo + 1)
        block = f(g("block"))
        def col(k):
            a = g(k) or []
            return [a[i] if i < len(a) else None for i in range(n)]
        hk, ck, em, inc, dv, rb, vp = col("hotkeys"), col("coldkeys"), col("emission"), col("incentives"), col("dividends"), col("block_at_registration"), col("validator_permit")
        rows = []
        for i in range(n):
            rows.append({"uid": i, "hk": str(hk[i]), "ck": str(ck[i]), "usd_day": f(em[i]) / 1e9 * per_day * px * (usd or 0),
                         "inc": f(inc[i]), "div": f(dv[i]), "age_days": (block - f(rb[i])) / 7200, "vp": bool(vp[i])})
        params = {}
        for k in ("immunity_period", "burn", "min_burn", "max_burn", "registration_allowed", "target_regs_per_interval",
                  "max_regs_per_block", "adjustment_interval", "difficulty", "owner_hotkey", "tempo", "name"):
            try:
                params[k] = str(g(k))
            except Exception:
                pass
        out = {"block": block, "usd": usd, "px": px, "tempo": tempo, "params": params, "keys": list(m.keys()), "rows": rows}
        json.dump(out, open("stats/cand3/sn5_now.json", "w"))
        print("SN5NOW block", block, "usd", usd, "px", px, "params", json.dumps(params)[:600])
        print("SN5NOW keys", list(m.keys())[:120])
asyncio.run(main())
