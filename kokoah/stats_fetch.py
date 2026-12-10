"""Fetch Kokoah's public subnet stats plus TAO and SN39 alpha prices (run in CI; no keys)."""
import json
import os
import urllib.request

UA = {"User-Agent": "Mozilla/5.0 (kokoah-stats)", "Accept": "application/json"}
os.makedirs("stats", exist_ok=True)


def get(url, name, data=None):
    try:
        req = urllib.request.Request(url, headers=dict(UA, **({"Content-Type": "application/json"} if data else {})),
                                     data=json.dumps(data).encode() if data else None)
        with urllib.request.urlopen(req, timeout=40) as r:
            b = r.read()
        open(f"stats/{name}", "wb").write(b)
        print("OK", url, len(b))
        return b
    except Exception as e:
        print("ERR", url, repr(e)[:200])
        return None


base = "https://api.kokoah.com"
for p in ["/subnet", "/subnet/leaderboard", "/subnet/stats", "/subnet/history", "/subnet/days", "/subnet/pool",
          "/subnet/config", "/subnet/rules", "/miners", "/v1/subnet", "/v1/subnet/leaderboard", "/v1/public-config"]:
    get(base + p, "kokoah" + p.replace("/", "_") + ".json")
get("https://api.coingecko.com/api/v3/simple/price?ids=bittensor,hyperliquid&vs_currencies=usd,jpy", "coingecko.json")
get("https://provider.trajrl.com/onboard/trajrl_provider.py", "trajrl_provider.py.txt")  # SN11 onboarding script, read only


def sn11_tempos(n=30, me="5GguVFuW4rzGEEyzpGELE6MTu1TcJgZDV7RWE4b4iJHz64Em"):
    """Public per-tempo SN11 settlement statements: price, pool, recycle, total and our verified unit-hours."""
    api = "https://provider.trajrl.com/api/subnet/v1/tempo/"
    rows = []
    def one(path):
        req = urllib.request.Request(api + path, headers={"Accept": "application/json", "User-Agent": "sn11-public-statement-reader"})
        with urllib.request.urlopen(req, timeout=30) as r:
            env = json.loads(r.read().decode())
        res = json.loads(env["result_json"])
        tot = mine = 0
        alloc_me = 0
        nhk = 0
        for acc in res.get("accounts", []):
            for h in acc.get("hotkeys", []):
                muh = sum(int(x.get("muh", 0)) for x in h.get("supply", []))
                tot += muh
                nhk += 1
                if h.get("hotkey") == me:
                    mine += muh
                    alloc_me += int(h.get("alloc_uusd", 0))
        return {"tempo": res["tempo"], "window": res.get("window"), "prices": res.get("prices"),
                "emission": res.get("emission"), "recycle_uusd": res.get("recycle", {}).get("alloc_uusd"),
                "total_muh": tot, "hotkeys": nhk, "my_muh": mine, "my_alloc_uusd": alloc_me}
    try:
        first = one("latest")
        rows.append(first)
        for t in range(first["tempo"] - 1, first["tempo"] - n, -1):
            try:
                rows.append(one(str(t)))
            except Exception as e:
                rows.append({"tempo": t, "err": repr(e)[:120]})
    except Exception as e:
        rows.append({"err": repr(e)[:300]})
    json.dump(rows, open("stats/sn11_tempos.json", "w"))
    for r in rows[:30]:
        print("T", json.dumps(r)[:600])


sn11_tempos()
get("https://api.hyperliquid.xyz/info", "hl_meta_ctxs.json", {"type": "metaAndAssetCtxs"})


async def chain():
    import bittensor as bt
    async with bt.Client("finney") as c:
        block = await c.block()
        prices = await c.read("alpha_prices")
        p = prices.get(39)
        p = float(getattr(p, "tao", p)) if p is not None else None
        try:
            tao_usd = await c.read("tao_usd_price")
            tao_usd = float(getattr(tao_usd, "tao", tao_usd))
        except Exception as e:
            tao_usd = repr(e)[:200]
        out = {"block": block, "sn39_tao_per_alpha": p, "tao_usd_chain": tao_usd}
        p11 = prices.get(11)
        out["sn11_tao_per_alpha"] = float(getattr(p11, "tao", p11)) if p11 is not None else None
        try:  # our SN11 provider hotkey (public address): is it earning?
            mg = await c.read("metagraph", netuid=11)
            hk = "5GguVFuW4rzGEEyzpGELE6MTu1TcJgZDV7RWE4b4iJHz64Em"
            hks = [str(h) for h in (mg.get("hotkeys") or [])]
            if hk in hks:
                i = hks.index(hk)
                for k in ("emission", "incentives", "block_at_registration", "tempo", "last_update", "alpha_stake", "total_stake", "tao_stake"):
                    v = mg.get(k)
                    out["sn11_" + k] = str(v[i]) if isinstance(v, (list, tuple)) and len(v) > i else str(v)
                out["sn11_uid"] = i
                em = mg.get("emission") or []
                out["sn11_total_emission"] = str(sum(float(getattr(x, "tao", x) or 0) for x in em))
            try:  # deregistration risk: who would be pruned before us
                def f(x):
                    try: return float(getattr(x, "tao", x) or 0)
                    except Exception: return 0.0
                em = [f(x) for x in (mg.get("emission") or [])]
                reg = [int(f(x)) for x in (mg.get("block_at_registration") or [])]
                ps = [f(x) for x in (mg.get("pruning_score") or [])]
                ip = int(f(mg.get("immunity_period") or 10800))
                n = len(em); me_i = hks.index(hk) if hk in hks else None
                imm = [block - reg[j] < ip for j in range(n)] if len(reg) == n else [False] * n
                me_e = em[me_i] if me_i is not None else None
                pr = {"num_uids": n, "max_uids": str(mg.get("max_uids")), "immune": sum(imm),
                      "zero_emission": sum(1 for e in em if e == 0),
                      "zero_emission_nonimmune": sum(1 for j in range(n) if em[j] == 0 and not imm[j]),
                      "nonimmune_below_me": sum(1 for j in range(n) if j != me_i and not imm[j] and em[j] < (me_e or 0)),
                      "nonimmune_total": sum(1 for j in range(n) if not imm[j]),
                      "my_emission": me_e, "my_rank_desc": (sorted(em, reverse=True).index(me_e) + 1) if me_e is not None else None,
                      "burn": str(mg.get("burn")), "top_em": sorted(em, reverse=True)[:16]}
                if len(reg) == n:
                    zage = sorted((block - reg[j]) / 7200 for j in range(n) if em[j] == 0)
                    pr["zero_age_days"] = {"min": round(zage[0], 1) if zage else None,
                        "median": round(zage[len(zage)//2], 1) if zage else None,
                        "max": round(zage[-1], 1) if zage else None,
                        "lt7d": sum(1 for a in zage if a < 7), "lt30d": sum(1 for a in zage if a < 30)}
                    pr["paid_age_days"] = sorted(round((block - reg[j]) / 7200, 1) for j in range(n) if em[j] > 0)
                    pr["net_registered_days"] = round((block - int(f(mg.get("network_registered_at") or block))) / 7200, 1)
                if ps and me_i is not None and len(ps) == n:
                    pr["nonimmune_ps_below_me"] = sum(1 for j in range(n) if j != me_i and not imm[j] and ps[j] < ps[me_i])
                for k in ("alpha_in", "alpha_out", "tao_in", "moving_price", "subnet_volume", "alpha_in_emission", "subnet_emission"):
                    if k in mg:
                        v = mg.get(k)
                        pr["pool_" + k] = str(v)[:80]
                print("PR", json.dumps(pr, default=str))
                out["sn11_prune"] = pr
            except Exception as e:
                print("PR err", repr(e)[:200])
            out["mg_keys"] = sorted(list(mg.keys()))[:80] if isinstance(mg, dict) else str(type(mg))
            for k in ("immunity_period", "max_uids", "registration_allowed"):
                if isinstance(mg, dict) and k in mg:
                    out["sn11_" + k] = str(mg[k])
        except Exception as e:
            out["sn11_err"] = repr(e)[:300]
        for name in ("subnet_hyperparameters", "hyperparameters", "immunity_period"):
            try:
                hp = await c.read(name, netuid=11)
                out["hp_" + name] = str(hp)[:1500]
                break
            except Exception as e:
                out["hp_err_" + name] = repr(e)[:150]
        return out


try:
    import asyncio
    out = asyncio.run(chain())
    json.dump(out, open("stats/sn39_chain.json", "w"), default=str)
    print("OK chain", out)
except Exception as e:
    print("ERR chain", repr(e)[:300])
