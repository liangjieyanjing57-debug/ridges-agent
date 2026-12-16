"""SN92 REAX check: who is paid, how much, how many operators (coldkeys), and which model each paid miner serves. Public data only."""
import asyncio, ipaddress, json, os, urllib.request
from concurrent.futures import ThreadPoolExecutor

os.makedirs("stats/cand3", exist_ok=True)
NET = 92


def f(x):
    try:
        return float(getattr(x, "tao", x) or 0)
    except Exception:
        try:
            return float(str(x))
        except Exception:
            return 0.0


def ip_port(ax):
    ip = port = None
    if isinstance(ax, dict):
        ip, port = ax.get("ip"), ax.get("port")
    else:
        ip, port = getattr(ax, "ip", None), getattr(ax, "port", None)
    try:
        if isinstance(ip, int) or (isinstance(ip, str) and ip.isdigit()):
            ip = str(ipaddress.ip_address(int(ip)))
    except Exception:
        pass
    return ip, port


def probe(ip, port):
    out = {}
    if not ip or not port or ip == "0.0.0.0":
        return {"axon": "none"}
    for path in ("/health", "/v1/models", "/models", "/info", "/"):
        try:
            with urllib.request.urlopen(f"http://{ip}:{port}{path}", timeout=6) as r:
                out[path] = f"{r.status} {r.read(400).decode(errors='replace')}"
        except Exception as e:
            out[path] = f"ERR {type(e).__name__}: {str(e)[:80]}"
    return out


async def main():
    import bittensor as bt
    async with bt.Client("finney") as c:
        prices = await c.read("alpha_prices")
        try:
            pr = await c.read("tao_usd_price"); usd = pr.get("feed_usd") or pr.get("accepted_usd")
        except Exception:
            usd = None
        m = await c.read("metagraph", netuid=NET)
        g = m.get
        n = len(g("hotkeys") or [])
        block = f(g("block"))
        cols = {k: (g(k) or []) for k in ("hotkeys", "coldkeys", "axons", "block_at_registration", "emission", "incentive", "dividends", "validator_permit", "last_update")}
        tempo = f(g("tempo")) or 360
        per_day = 7200 / (tempo + 1)
        px = f(prices.get(NET))
        print("SN92 block", block, "n", n, "burn_tao", f(g("burn")) / 1e9, "immunity", f(g("immunity_period")), "tempo", tempo, "px_tao", px, "usd", usd)
        rows = []
        for i in range(n):
            em = f(cols["emission"][i]) / 1e9 * per_day if i < len(cols["emission"]) else 0.0
            inc = f(cols["incentive"][i]) if i < len(cols["incentive"]) else 0.0
            dv = f(cols["dividends"][i]) if i < len(cols["dividends"]) else 0.0
            vp = bool(cols["validator_permit"][i]) if i < len(cols["validator_permit"]) else False
            ip, port = ip_port(cols["axons"][i] if i < len(cols["axons"]) else None)
            rows.append({"uid": i, "ck": str(cols["coldkeys"][i]), "hk": str(cols["hotkeys"][i]), "alpha_day": em, "tao_day": em * px,
                         "usd_day": em * px * (usd or 0), "inc": inc, "div": dv, "vp": vp, "ip": ip, "port": port,
                         "age_d": round((block - f(cols["block_at_registration"][i])) / 7200, 2)})
        miners = [r for r in rows if r["alpha_day"] > 0 and r["div"] == 0 and not r["vp"]]
        vals = [r for r in rows if r["alpha_day"] > 0 and (r["div"] > 0 or r["vp"])]
        print("SN92 VALIDATOR-ish", [(r["uid"], round(r["alpha_day"], 1), r["ck"][:6]) for r in vals][:20])
        tot_m = sum(r["alpha_day"] for r in miners)
        tot_all = sum(r["alpha_day"] for r in rows)
        print("SN92 total_alpha_day", round(tot_all, 1), "miner_alpha_day", round(tot_m, 1), "miner_tao_day", round(tot_m * px, 3), "miner_usd_day", round(tot_m * px * (usd or 0)))
        print("SN92 paid_miners", len(miners), "coldkeys", len({r["ck"] for r in miners}))
        with ThreadPoolExecutor(16) as ex:
            probes = list(ex.map(lambda r: probe(r["ip"], r["port"]), miners))
        for r, p in zip(sorted(miners, key=lambda r: -r["alpha_day"]), [probes[miners.index(r)] for r in sorted(miners, key=lambda r: -r["alpha_day"])]):
            r["probe"] = p
            share = r["alpha_day"] / tot_m if tot_m else 0
            print("SN92 MINER uid", r["uid"], "ck", r["ck"][:8], "share%", round(share * 100, 2), "alpha_day", round(r["alpha_day"], 2), "tao_day", round(r["tao_day"], 3),
                  "usd_day", round(r["usd_day"]), "age_d", r["age_d"], "port", r["port"])
            for k, v in p.items():
                if not v.startswith("ERR") or k == "/health":
                    print("   ", k, v[:300].replace("\n", " "))
        json.dump({"block": block, "px": px, "usd": usd, "burn": f(g("burn")) / 1e9, "rows": rows}, open("stats/cand3/sn92.json", "w"))


asyncio.run(main())
