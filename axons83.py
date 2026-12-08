"""SN83 (CliqueAI): how each operator serves its UIDs. Read-only chain read.

Writes counts only (no addresses): per coldkey, how many UIDs, how many distinct server
addresses and /24 networks they use, how many UIDs serve nothing, and pay. Also, for single-UID
owners, whether each one is serving at all.
"""
import asyncio
import collections
import hashlib
import json
import os
import traceback

import bittensor as bt


def endpoint(axon):
    if not isinstance(axon, dict):
        return None, None
    ip = int(axon.get("ip") or 0)
    if not ip:
        return None, None
    return ip, int(axon.get("port") or 0)


async def main():
    out = {"ok": False}
    try:
        async with bt.Client("finney") as c:
            out["block"] = await c.block()
            g = await c.read("metagraph", netuid=83)
            hk, ck = g["hotkeys"], g["coldkeys"]
            ax, em = g.get("axons") or [], g.get("emission") or []
            vp, reg = g.get("validator_permit") or [], g.get("block_at_registration") or []
            ops = collections.defaultdict(lambda: {"uids": 0, "ips": set(), "nets": set(), "unserved": 0, "ports": set(), "emission": 0})
            singles_detail = []
            per_uid = []
            for uid in range(len(hk)):
                ip, port = endpoint(ax[uid] if uid < len(ax) else None)
                o = ops[ck[uid][:6]]
                o["uids"] += 1
                o["emission"] += int(em[uid] or 0)
                if ip is None:
                    o["unserved"] += 1
                else:
                    o["ips"].add(hashlib.sha256(str(ip).encode()).hexdigest()[:10])
                    o["nets"].add(hashlib.sha256(str(ip >> 8).encode()).hexdigest()[:10])
                    o["ports"].add(port)
                per_uid.append({"uid": uid, "ck": ck[uid][:6], "served": ip is not None, "vp": bool(vp[uid]) if uid < len(vp) else None,
                                "reg": reg[uid] if uid < len(reg) else None, "em": int(em[uid] or 0)})
            out["operators"] = {k: {"uids": v["uids"], "distinct_addresses": len(v["ips"]), "distinct_24_networks": len(v["nets"]),
                                    "unserved": v["unserved"], "distinct_ports": len(v["ports"]), "emission": v["emission"]}
                                for k, v in ops.items()}
            out["per_uid"] = per_uid
            out["ok"] = True
    except Exception:
        out["err"] = traceback.format_exc()[-1500:]
    os.makedirs("out", exist_ok=True)
    json.dump(out, open("out/axons83.json", "w"))
    print("ok", out.get("ok"))
    for k, v in sorted((out.get("operators") or {}).items(), key=lambda kv: -kv[1]["uids"]):
        print(k, v)


asyncio.run(main())
