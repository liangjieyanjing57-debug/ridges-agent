"""Every subnet's miner pool right now: size, who takes it, how crowded, what it costs to enter.
Output: out/scan2.json"""
import asyncio, json, os, time, traceback
import urllib.request
import bittensor as bt

SEM = asyncio.Semaphore(6)


def plain(v):
    return json.loads(json.dumps(v, default=lambda o: getattr(o, "__dict__", str(o))))


def f(x):
    try:
        return float(x)
    except Exception:
        try:
            return float(getattr(x, "tao"))
        except Exception:
            return None


async def one(c, v, n, head, out):
    r = {"netuid": n}
    async with SEM:
        try:
            mg = await v.read("metagraph", netuid=n)
            hk, ck = mg.get("hotkeys") or [], mg.get("coldkeys") or []
            inc = [f(x) or 0.0 for x in (mg.get("incentives") or [])]
            tot = sum(inc) or 0.0
            reg = [int(x) for x in (mg.get("block_at_registration") or [])]
            axons = mg.get("axons") or []
            r.update({
                "name": str(mg.get("name")), "identity": plain(mg.get("identity")),
                "reg_at": int(mg.get("network_registered_at") or 0), "num_uids": int(mg.get("num_uids") or len(hk)),
                "max_uids": int(mg.get("max_uids") or 0), "burn": f(mg.get("burn")), "immunity": mg.get("immunity_period"),
                "tao_in": f(mg.get("tao_in")), "alpha_in": f(mg.get("alpha_in")), "tempo": mg.get("tempo"),
                "collateral_min": plain(mg.get("collateral_min")), "owner_ck": str(mg.get("owner_coldkey")),
                "owner_hk": str(mg.get("owner_hotkey")), "reg_allowed": mg.get("registration_allowed"),
            })
            by_ck = {}
            for i, x in enumerate(inc):
                if x > 0:
                    by_ck[ck[i]] = by_ck.get(ck[i], 0.0) + x
            earners = sorted(((x / tot, k) for k, x in by_ck.items()), reverse=True) if tot else []
            top_uid = max(range(len(inc)), key=lambda i: inc[i]) if inc else None
            r["earning_uids"] = sum(1 for x in inc if x > 0)
            r["earning_cks"] = len(by_ck)
            r["cks_over_1pct"] = sum(1 for s, _ in earners if s > 0.01)
            r["top_ck_share"] = earners[0][0] if earners else 0.0
            r["top3_ck_share"] = sum(s for s, _ in earners[:3])
            r["top_is_owner_ck"] = bool(earners) and earners[0][1] == r["owner_ck"]
            r["owner_ck_share"] = sum(s for s, k in earners if k == r["owner_ck"])
            if top_uid is not None:
                r["top_uid"] = top_uid
                r["top_hk"] = hk[top_uid]
                r["top_reg_block"] = reg[top_uid] if top_uid < len(reg) else None
            r["regs_7d"] = sum(1 for b in reg if b > head - 50400)
            r["regs_1d"] = sum(1 for b in reg if b > head - 7200)
            serving = 0
            for a in axons:
                ip = (a.get("ip") if isinstance(a, dict) else getattr(a, "ip", None))
                if ip not in (None, 0, "0", "0.0.0.0", ""):
                    serving += 1
            r["serving"] = serving
            r["validators"] = sum(1 for x in (mg.get("validator_permit") or []) if x)
        except Exception as e:  # noqa: BLE001
            r["mg_err"] = repr(e)[:200]
        try:
            w = plain(await c.read("subnet_emission_weights", netuid=n))
            r["shares"] = (w or {}).get("shares")
        except Exception as e:  # noqa: BLE001
            r["w_err"] = repr(e)[:120]
        try:
            cm = plain(await c.read("commitments", netuid=n))
            blocks = [x.get("block") for x in cm if isinstance(x, dict) and isinstance(x.get("block"), int)]
            r["commit_total"] = len(cm)
            r["commit_14d"] = sum(1 for b in blocks if b > head - 100800)
            r["commit_newest_age_d"] = (head - max(blocks)) / 7200 if blocks else None
        except Exception as e:  # noqa: BLE001
            r["c_err"] = repr(e)[:120]
    out[n] = r


async def main():
    out = {"started": time.strftime("%FT%TZ", time.gmtime())}
    try:
        try:
            with urllib.request.urlopen("https://api.coingecko.com/api/v3/simple/price?ids=bittensor&vs_currencies=jpy,usd", timeout=20) as resp:
                out["tao_price"] = json.loads(resp.read().decode())
        except Exception as e:  # noqa: BLE001
            out["tao_price_err"] = repr(e)[:200]
        async with bt.Client("finney") as c:
            head = await c.block()
            out["head"] = head
            v = await c.at(head)
            subs = await c.read("subnets")
            nets = sorted(s.netuid for s in subs if s.netuid != 0)
            res = {}
            await asyncio.gather(*[one(c, v, n, head, res) for n in nets])
            out["subnets"] = res
    except Exception:  # noqa: BLE001
        out["fatal"] = traceback.format_exc()[-1500:]
    out["finished"] = time.strftime("%FT%TZ", time.gmtime())
    os.makedirs("out", exist_ok=True)
    json.dump(out, open("out/scan2.json", "w"), default=str)


asyncio.run(main())
