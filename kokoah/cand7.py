"""SN50: are validators active? last_update (blocks ago) and stake for validator-permit UIDs; our UID 18 row."""
import asyncio

def f(x):
    try:
        return float(getattr(x, "tao", x) or 0)
    except Exception:
        return float(str(x)) if str(x).replace('.', '', 1).isdigit() else 0.0

async def main():
    import bittensor as bt
    async with bt.Client("finney") as c:
        m = await c.read("metagraph", netuid=50)
        g = m.get
        block = f(g("block"))
        hk, vp, lu, st, ax, inc, em = (g(k) or [] for k in ("hotkeys", "validator_permit", "last_update", "total_stake", "axons", "incentive", "emission"))
        print("SN50 block", block, "n", len(hk), "keys", [k for k in ("stake", "total_stake", "alpha_stake", "tao_stake") if g(k) is not None])
        stake = g("total_stake") or g("alpha_stake") or g("stake") or []
        rows = []
        for i in range(len(hk)):
            if i < len(vp) and vp[i]:
                rows.append((f(stake[i]) if i < len(stake) else 0, i, str(hk[i])[:8], round((block - f(lu[i])) / 300, 1) if i < len(lu) else None))
        for r in sorted(rows, reverse=True)[:15]:
            print("SN50 VAL stake", round(r[0]), "uid", r[1], r[2], "last_update_hours_ago", r[3])
        i = 18
        print("SN50 UID18", str(hk[i])[:8], "axon", ax[i] if i < len(ax) else None, "last_update_h", round((block - f(lu[i])) / 300, 1), "em", em[i] if i < len(em) else None)
        mins = [round((block - f(lu[j])) / 300, 1) for j in range(len(hk)) if not (j < len(vp) and vp[j])]
        print("SN50 miners last_update_h sample", sorted(mins)[:5], sorted(mins)[-5:])

asyncio.run(main())
