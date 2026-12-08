"""Read SN92 (REAX) miner commitments and pay from the chain. Read-only."""
import asyncio, json, os, traceback
import bittensor as bt


def plain(o):
    if isinstance(o, dict):
        return {str(k): plain(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [plain(v) for v in o]
    if hasattr(o, "__dict__") and not isinstance(o, (str, bytes)):
        return {k: plain(v) for k, v in vars(o).items() if not k.startswith("_")}
    if isinstance(o, (int, float, str, bool)) or o is None:
        return o
    return str(o)


async def main():
    out = {"ok": False}
    try:
        async with bt.Client("finney") as c:
            out["block"] = await c.block()
            try:
                out["commitments"] = plain(await c.read("commitments", netuid=92))
            except Exception as e:
                out["commit_err"] = repr(e)[:500]
            mg = await c.read("metagraph", netuid=92)
            keep = ("hotkeys", "coldkeys", "emission", "incentives", "dividends", "block_at_registration", "tempo", "owner_hotkey")
            out["mg"] = {k: plain(v) for k, v in (mg or {}).items() if k in keep}
            out["ok"] = True
    except Exception:
        out["err"] = traceback.format_exc()[-1500:]
    os.makedirs("out", exist_ok=True)
    json.dump(out, open("out/reax.json", "w"))
    com = out.get("commitments")
    print("ok", out.get("ok"), "commitments type", type(com).__name__, "len", len(com) if hasattr(com, "__len__") else "-", out.get("commit_err", ""))


asyncio.run(main())
