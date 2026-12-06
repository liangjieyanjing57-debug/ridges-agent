"""SN24 history: per-UID earnings, earner counts, price and survival of hotkeys across past blocks. Output: out/sn24hist.json"""
import asyncio, json, os, time, traceback
import bittensor as bt

NETUID = 24
DAYS = [0, 1, 2, 3, 5, 7, 10, 14, 18, 20]


def fl(x):
    try:
        return float(x)
    except Exception:
        try:
            return float(getattr(x, "tao"))
        except Exception:
            return 0.0


def plain(o):
    if hasattr(o, "__dict__"):
        return {k: (v if isinstance(v, (int, float, str, type(None))) else str(v)) for k, v in vars(o).items() if not k.startswith("_")}
    return str(o)


async def snap(c, b):
    v = await c.at(b)
    r = {"block": b}
    try:
        mg = await v.read("metagraph", netuid=NETUID)
        r["inc"] = [fl(x) for x in (mg.get("incentives") or [])]
        r["hk"] = list(mg.get("hotkeys") or [])
        r["ck"] = list(mg.get("coldkeys") or [])
        r["reg"] = [int(x) for x in (mg.get("block_at_registration") or [])]
        r["vp"] = [bool(x) for x in (mg.get("validator_permit") or [])]
        for k in ("alpha_out_emission", "burn", "max_uids", "num_uids", "immunity_period", "tao_in", "owner_hotkey", "owner_coldkey"):
            val = mg.get(k)
            r[k] = val if isinstance(val, (int, float, str)) else fl(val)
    except Exception as e:  # noqa: BLE001
        r["mg_err"] = repr(e)[:300]
    try:
        r["price"] = await v.read("alpha_price", netuid=NETUID)
    except Exception as e:  # noqa: BLE001
        r["price_err"] = repr(e)[:200]
    try:
        r["tao_usd"] = plain(await v.read("tao_usd_price"))
    except Exception as e:  # noqa: BLE001
        r["tao_usd_err"] = repr(e)[:200]
    try:
        ew = await v.read("subnet_emission_weights", netuid=NETUID)
        r["shares"] = getattr(ew, "shares", None) if ew else None
    except Exception as e:  # noqa: BLE001
        r["shares_err"] = repr(e)[:200]
    return r


async def main():
    out = {"started": time.strftime("%FT%TZ", time.gmtime()), "snaps": []}
    try:
        async with bt.Client("archive") as c:
            head = await c.block()
            out["head"] = head
            for d in DAYS:
                b = head - 7200 * d
                try:
                    out["snaps"].append({"days_ago": d, **(await snap(c, b))})
                except Exception as e:  # noqa: BLE001
                    out["snaps"].append({"days_ago": d, "block": b, "err": repr(e)[:300]})
    except Exception:  # noqa: BLE001
        out["fatal"] = traceback.format_exc()[-1500:]
    os.makedirs("out", exist_ok=True)
    json.dump(out, open("out/sn24hist.json", "w"), default=str)


asyncio.run(main())
