"""Subset history: per-UID miner earnings at several past blocks, incl. young UIDs. Output: out/subhist.json"""
import asyncio, json, os, time, traceback
import bittensor as bt
from bittensor._generated import storage as st

SM = st.SubtensorModule
DAYS = [10, 14, 21]
ONLY = [5, 83, 31, 79, 101, 33, 22, 21, 62, 107, 15, 89, 28, 11, 24, 13, 67, 32]


def num(x):
    for a in ("rao", "value"):
        if hasattr(x, a):
            try:
                return int(getattr(x, a))
            except Exception:
                pass
    try:
        return int(x)
    except Exception:
        try:
            return float(x)
        except Exception:
            return None


def vec(x):
    if x is None:
        return []
    if isinstance(x, (list, tuple)):
        return [num(y) if not isinstance(y, (int, float)) else y for y in x]
    v = getattr(x, "value", x)
    return [num(y) if not isinstance(y, (int, float)) else y for y in (v or [])]


def tao_usd(x):
    for k in ("accepted_usd", "feed_usd"):
        if isinstance(x, dict) and k in x:
            return float(x[k])
        if hasattr(x, k):
            return float(getattr(x, k))
    return None


async def snap(c, b, nets):
    r = {"block": b, "nets": {}}
    try:
        r["tao_usd"] = tao_usd(await (await c.at(b)).read("tao_usd_price"))
    except Exception as e:  # noqa: BLE001
        r["tao_usd_err"] = repr(e)[:200]
    try:
        ap = await (await c.at(b)).read("alpha_prices")
        r["prices"] = {int(k): float(getattr(v, "tao_per_alpha", v) if not isinstance(v, (int, float)) else v) for k, v in dict(ap).items()}
    except Exception as e:  # noqa: BLE001
        r["prices_err"] = repr(e)[:200]
    ps = [[n] for n in nets]
    out = {}
    for name in ("Emission", "Dividends", "Tempo", "SubnetAlphaOutEmission", "SubnetOwnerHotkey", "Burn", "SubnetworkN"):
        try:
            out[name] = await c.query_batch(getattr(SM, name), ps, block=b)
        except Exception as e:  # noqa: BLE001
            r.setdefault("errs", {})[name] = repr(e)[:200]
            out[name] = [None] * len(nets)
    owners = [[n, str(h)] for n, h in zip(nets, out["SubnetOwnerHotkey"]) if h]
    owner_uid = {}
    try:
        res = await c.query_batch(SM.Uids, owners, block=b)
        owner_uid = {p[0]: num(u) for p, u in zip(owners, res) if u is not None}
    except Exception as e:  # noqa: BLE001
        r.setdefault("errs", {})["Uids"] = repr(e)[:200]

    sem = asyncio.Semaphore(8)

    async def regs(n):
        async with sem:
            try:
                m = await c.query_map(SM.BlockAtRegistration, [n], block=b)
                return n, {int(num(k[-1] if isinstance(k, (list, tuple)) else k)): num(v) for k, v in m}
            except Exception as e:  # noqa: BLE001
                return n, {"err": repr(e)[:120]}

    reg = {}
    for i, n in enumerate(nets):
        r["nets"][n] = {
            "em": vec(out["Emission"][i]), "div": vec(out["Dividends"][i]),
            "tempo": num(out["Tempo"][i]), "aoe": num(out["SubnetAlphaOutEmission"][i]),
            "burn": num(out["Burn"][i]), "n": num(out["SubnetworkN"][i]),
            "owner_uid": owner_uid.get(n), "reg": reg.get(n),
        }
    return r


async def main():
    out = {"started": time.strftime("%FT%TZ", time.gmtime()), "snaps": []}
    try:
        async with bt.Client("archive") as c:
            head = await c.block()
            out["head"] = head
            added = await c.query_map(SM.NetworksAdded, [])
            nets = sorted(int(num(k[-1] if isinstance(k, (list, tuple)) else k)) for k, v in added if v)
            nets = [n for n in nets if n in ONLY]
            out["nets"] = nets
            for d in DAYS:
                b = head - 7200 * d
                t0 = time.time()
                try:
                    s = await snap(c, b, nets)
                    s["days_ago"] = d
                    s["secs"] = round(time.time() - t0, 1)
                    out["snaps"].append(s)
                except Exception:  # noqa: BLE001
                    out["snaps"].append({"days_ago": d, "block": b, "err": traceback.format_exc()[-600:]})
    except Exception:  # noqa: BLE001
        out["fatal"] = traceback.format_exc()[-1500:]
    out["finished"] = time.strftime("%FT%TZ", time.gmtime())
    os.makedirs("out", exist_ok=True)
    json.dump(out, open("out/subhist.json", "w"), default=str)


asyncio.run(main())
