"""SN5 Hone: validators (stake share, recent weight setting) and registration churn. Public chain data only."""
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
        m = await c.read("metagraph", netuid=5)
        g = m.get
        n = len(g("hotkeys") or [])
        def col(k):
            a = g(k) or []
            return [a[i] if i < len(a) else None for i in range(n)]
        hk, ck = col("hotkeys"), col("coldkeys")
        ast, ts, vp, dv, lu, rb, inc = col("alpha_stake"), col("total_stake"), col("validator_permit"), col("dividends"), col("last_update"), col("block_at_registration"), col("incentives")
        block = f(g("block"))
        rows = [{"uid": i, "hk": str(hk[i])[:8], "ck": str(ck[i])[:6], "alpha": f(ast[i]) / 1e9, "total": f(ts[i]) / 1e9,
                 "vpermit": bool(vp[i]) if vp[i] is not None else None, "div": f(dv[i]), "since_update": block - f(lu[i]),
                 "age_days": (block - f(rb[i])) / 7200, "inc": f(inc[i])} for i in range(n)]
        tot = sum(r["total"] for r in rows) or 1
        vals = [r for r in rows if r["div"] > 0 or (r["vpermit"] and r["total"] / tot >= 0.0075)]
        for r in sorted(vals, key=lambda r: -r["total"]):
            print("HONEVAL", json.dumps(dict(r, share=round(r["total"] / tot, 4))))
        ages = sorted(r["age_days"] for r in rows)
        print("HONEREG youngest ages(days)", [round(a, 2) for a in ages[:30]])
        print("HONEREG registered in last 1d", sum(1 for a in ages if a <= 1), "last 3d", sum(1 for a in ages if a <= 3), "burn", f(g("burn")))
        json.dump({"block": block, "rows": rows}, open("stats/cand3/sn5.json", "w"))
asyncio.run(main())
