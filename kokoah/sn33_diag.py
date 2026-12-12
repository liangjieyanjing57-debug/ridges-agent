"""Read-only SN33 diagnosis: are our three test slots visible to validators the same way other recent slots are?
Compares axon serving info, commitment presence and earnings for every slot registered in the last ~3 days."""
import asyncio
import json
import os

CK_PREFIX = "5EqJSjjCf3Pc94por5ep4sNyUCUVtuVCqkzQNLKVas"


def f(x):
    try:
        return float(getattr(x, "tao", x) or 0)
    except Exception:
        return 0.0


def ax(a):
    if a is None:
        return None
    if isinstance(a, dict):
        return {k: str(a.get(k)) for k in ("ip", "port", "ip_type", "version", "block") if k in a}
    return {k: str(getattr(a, k, None)) for k in ("ip", "port", "ip_type", "version", "block")}


async def main():
    import bittensor as bt
    out = {}
    async with bt.Client("finney") as c:
        block = await c.block()
        mg = await c.read("metagraph", netuid=33)
        g = lambda k: mg.get(k) or []
        hks = [str(h) for h in g("hotkeys")]
        cks = [str(h) for h in g("coldkeys")]
        em = [f(x) for x in g("emission")]
        inc = [f(x) for x in g("incentives")]
        reg = [int(f(x)) for x in g("block_at_registration")]
        lu = [int(f(x)) for x in g("last_update")]
        vp = list(g("validator_permit"))
        st = [f(x) for x in g("total_stake")]
        axons = list(g("axons"))
        out["block"] = block
        out["n"] = len(hks)
        out["axon_sample_type"] = str(type(axons[0])) if axons else None
        vals = [i for i in range(len(hks)) if vp and vp[i]]
        out["validators"] = [{"uid": i, "stake": round(st[i], 1), "blocks_since_update": block - lu[i]} for i in vals]
        try:
            cm = await c.read("commitments", netuid=33)
            byhk = {str(r.get("hotkey")): r for r in cm}
            out["commitments_total"] = len(cm)
        except Exception as e:
            byhk = {}
            out["commitments_err"] = repr(e)[:300]
        rows = []
        for i in range(len(hks)):
            age_h = (block - reg[i]) * 12 / 3600
            mine = cks[i].startswith(CK_PREFIX)
            if age_h <= 72 or mine:
                r = byhk.get(hks[i])
                rows.append({"uid": i, "mine": mine, "age_h": round(age_h, 1), "em": em[i], "inc": inc[i],
                             "axon": ax(axons[i]) if i < len(axons) else None,
                             "commit_block": (r or {}).get("block"), "commit_status": (r or {}).get("status"),
                             "commit_len": len(str((r or {}).get("commitment") or "")),
                             "ck": cks[i][:6]})
        out["recent"] = sorted(rows, key=lambda r: r["age_h"])
        try:
            w = await c.read("weights", netuid=33)
            want = {r["uid"] for r in rows}
            out["weights_for_recent"] = {str(v): {str(u): round(x, 6) for u, x in row.items() if u in want}
                                         for v, row in w.items() if v in set(vals)}
            out["weights_row_sizes"] = {str(v): len(row) for v, row in w.items() if v in set(vals)}
            try:
                tl = await c.read("timelocked_weight_commits", netuid=33)
                out["timelocked_commits"] = str(tl)[:1500]
            except Exception as e:
                out["tl_err"] = repr(e)[:200]
        except Exception as e:
            out["weights_err"] = repr(e)[:300]
        # how many of ALL slots serve the dummy endpoint and how many have commitments
        dummy = 0
        for a in axons:
            d = ax(a) or {}
            if "192.0.2.1" in str(d.get("ip")) or str(d.get("ip")) == "3221225985":
                dummy += 1
        out["dummy_axon_count"] = dummy
    os.makedirs("stats", exist_ok=True)
    json.dump(out, open("stats/sn33_diag.json", "w"), default=str)
    print("SN33DIAG", json.dumps(out, default=str)[:20000])


try:
    asyncio.run(main())
except Exception as e:
    print("ERR sn33diag", repr(e)[:400])
