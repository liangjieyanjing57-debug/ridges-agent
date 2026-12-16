"""All-subnet scan: where do NEW miners (registered < 14 days ago) earn >= $100/day, and how many coldkeys do? Public data only."""
import asyncio, json, os, statistics

os.makedirs("stats/cand3", exist_ok=True)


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
    out = []
    async with bt.Client("finney") as c:
        prices = await c.read("alpha_prices")
        try:
            pr = await c.read("tao_usd_price"); usd = pr.get("feed_usd") or pr.get("accepted_usd")
        except Exception:
            usd = None
        nets = [44, 114, 41, 50, 28, 35]
        print("SCAN usd", usd, "nets", len(nets))
        for net in nets:
            try:
                m = await asyncio.wait_for(c.read("metagraph", netuid=net), 60)
            except Exception as e:
                print("SCAN fail", net, repr(e)[:80]); continue
            g = m.get
            n = len(g("hotkeys") or [])
            if not n:
                continue
            block = f(g("block"))
            tempo = f(g("tempo")) or 360
            per_day = 7200 / (tempo + 1)
            px = f(prices.get(net))
            cols = {k: (g(k) or []) for k in ("coldkeys", "block_at_registration", "emission", "dividends", "validator_permit")}
            rows = []
            for i in range(n):
                em = f(cols["emission"][i]) / 1e9 * per_day if i < len(cols["emission"]) else 0.0
                dv = f(cols["dividends"][i]) if i < len(cols["dividends"]) else 0.0
                vp = bool(cols["validator_permit"][i]) if i < len(cols["validator_permit"]) else False
                if em <= 0 or dv > 0 or vp:
                    continue
                rows.append({"ck": str(cols["coldkeys"][i]), "usd": em * px * (usd or 0),
                             "age": (block - f(cols["block_at_registration"][i])) / 7200})
            if not rows:
                continue
            rows.sort(key=lambda r: -r["usd"])
            tot = sum(r["usd"] for r in rows)
            top1 = rows[0]["usd"] / tot if tot else 0
            body = rows[1:] if top1 > 0.3 else rows  # drop an owner/burn sink
            ck100 = {r["ck"] for r in body if r["usd"] >= 100}
            new100 = [r for r in body if r["usd"] >= 100 and r["age"] < 14]
            new60 = [r for r in body if r["usd"] >= 60 and r["age"] < 14]
            usds = [r["usd"] for r in body]
            d = {"net": net, "burn_usd": round(f(g("burn")) / 1e9 * (usd or 0)), "miner_usd_day": round(tot), "top1": round(top1, 2),
                 "paid_hk": len(body), "ck_ge100": len(ck100), "new_ge100": len(new100), "new_ge100_ck": len({r["ck"] for r in new100}),
                 "new_ge60": len(new60), "median_usd": round(statistics.median(usds)) if usds else 0,
                 "p90_usd": round(sorted(usds)[int(len(usds) * 0.9)]) if usds else 0,
                 "new_top": [round(r["usd"]) for r in new100[:6]]}
            out.append(d)
            for r in body[:25]:
                print("ROW", net, r["ck"][:8], round(r["usd"]), round(r["age"], 1))
            print("SCAN", json.dumps(d))
    json.dump(out, open("stats/cand3/scan.json", "w"))
    print("SCAN RANK by new_ge100_ck")
    for d in sorted(out, key=lambda d: (-d["new_ge100_ck"], -d["ck_ge100"]))[:40]:
        print("RANK", json.dumps(d))


asyncio.run(main())
