"""Read-only check of our own wallet: free TAO, every stake position, the unstake quote for SN11, and how
our three SN33 test hotkeys are doing. Uses public chain data only; no keys are involved.
"""
import asyncio
import json
import os

SN11_HK = "5GguVFuW4rzGEEyzpGELE6MTu1TcJgZDV7RWE4b4iJHz64Em"
SN33_HK_PREFIX = "5DhAwJbYxCrLi2zmEfJeK6UU2Yw9szUe3C3QTCguA"  # sn33a, as shown by btcli
CK_PREFIX = "5EqJSjjCf3Pc94por5ep4sNyUCUVtuVCqkzQNLKVas"
SN50_HK = "5DAATGdHfs3XdtiYgU15wjHnV3nBReuNn8mYGKyNJV8ELXLC"


def f(x):
    # bittensor 11 Balance: .tao raises on alpha balances and str() uses the subnet's own symbol,
    # so read .amount (the number in the balance's own currency) first.
    if hasattr(x, "rao") and hasattr(x, "netuid"):
        try:
            return float(x.amount)
        except Exception:
            pass
    try:
        return float(getattr(x, "tao", x) or 0)
    except Exception:
        try:
            return float(str(x).replace("τ", "").replace("α", "").strip() or 0)
        except Exception:
            return 0.0


async def main():
    import bittensor as bt
    out = {}
    async with bt.Client("finney") as c:
        block = await c.block()
        out["block"] = block
        prices = await c.read("alpha_prices")
        try:
            out["tao_usd"] = f(await c.read("tao_usd_price"))
        except Exception as e:
            out["tao_usd_err"] = repr(e)[:200]
        out["p11"] = f(prices.get(11))
        out["p33"] = f(prices.get(33))

        mg11 = await c.read("metagraph", netuid=11)
        hks11 = [str(h) for h in mg11.get("hotkeys") or []]
        cks11 = [str(h) for h in mg11.get("coldkeys") or []]
        ck = cks11[hks11.index(SN11_HK)] if SN11_HK in hks11 else None
        out["coldkey_found_via_sn11"] = bool(ck)
        out["coldkey_prefix_matches"] = bool(ck and ck.startswith(CK_PREFIX))
        if SN11_HK in hks11:
            i = hks11.index(SN11_HK)
            out["sn11_uid"] = i
            out["sn11_emission_per_tempo"] = f((mg11.get("emission") or [])[i])
            out["sn11_alpha_stake_on_hotkey"] = f((mg11.get("alpha_stake") or [0] * (i + 1))[i])

        mg33 = await c.read("metagraph", netuid=33)
        hks33 = [str(h) for h in mg33.get("hotkeys") or []]
        cks33 = [str(h) for h in mg33.get("coldkeys") or []]
        if ck is None:
            for j, h in enumerate(hks33):
                if h.startswith(SN33_HK_PREFIX):
                    ck = cks33[j]
        em = [f(x) for x in mg33.get("emission") or []]
        inc = [f(x) for x in mg33.get("incentives") or []]
        reg = [int(f(x)) for x in mg33.get("block_at_registration") or []]
        mine = []
        for j, c_ in enumerate(cks33):
            if ck and c_ == ck:
                mine.append({"uid": j, "hk": hks33[j][:10], "is_sn33a": hks33[j].startswith(SN33_HK_PREFIX),
                             "age_h": round((block - reg[j]) * 12 / 3600, 2) if reg else None,
                             "emission_per_tempo": em[j] if em else None, "incentive": inc[j] if inc else None})
        out["sn33_mine"] = mine
        try:
            out["sn33_burn"] = f(await c.read("burn", netuid=33))
        except Exception as e:
            out["sn33_burn_err"] = repr(e)[:200]

        # SN50 Synth: our push-miner hotkey (registered 2026-12-18 as UID 18)
        try:
            out["p50"] = f(prices.get(50))
            mg50 = await c.read("metagraph", netuid=50)
            hks50 = [str(h) for h in mg50.get("hotkeys") or []]
            em50 = [f(x) for x in mg50.get("emission") or []]
            inc50 = [f(x) for x in mg50.get("incentives") or []]
            out["sn50_miner_emission_per_tempo_total"] = sum(e for e, i_ in zip(em50, inc50) if i_ > 0)
            if SN50_HK in hks50:
                i = hks50.index(SN50_HK)
                out["sn50_uid"] = i
                out["sn50_emission_per_tempo"] = f((mg50.get("emission") or [0] * (i + 1))[i])
                out["sn50_incentive"] = f((mg50.get("incentives") or [0] * (i + 1))[i])
                out["sn50_alpha_stake_on_hotkey"] = f((mg50.get("alpha_stake") or [0] * (i + 1))[i])
                reg50 = mg50.get("block_at_registration") or []
                if reg50:
                    out["sn50_age_d"] = round((block - int(f(reg50[i]))) * 12 / 86400, 2)
            else:
                out["sn50_uid"] = None
        except Exception as e:
            out["sn50_err"] = repr(e)[:200]

        if ck:
            out["free_tao"] = f(await c.read("balance", coldkey_ss58=ck))
            pos = await c.read("stake_for_coldkey", coldkey_ss58=ck)
            out["positions"] = [{"netuid": int(p.netuid), "hk": str(p.hotkey)[:10], "stake": f(p.stake),
                                 "registered": bool(p.is_registered)} for p in pos]
            a11 = sum(p["stake"] for p in out["positions"] if p["netuid"] == 11)
            out["sn11_alpha_total"] = a11
            for amt in (a11, a11 - 43.0, 40.0):
                if amt and amt > 0:
                    try:
                        q = await c.read("quote_unstake", netuid=11, amount_alpha=round(amt, 4))
                        out.setdefault("quotes", []).append({"alpha": round(amt, 4), "tao_out": f(q.tao),
                                                              "fee": f(q.tao_fee), "slippage": f(q.tao_slippage)})
                    except Exception as e:
                        out.setdefault("quote_err", []).append(repr(e)[:200])
    os.makedirs("stats", exist_ok=True)
    json.dump(out, open("stats/wallet.json", "w"), default=str)
    print("WALLET", json.dumps(out, default=str))


try:
    asyncio.run(main())
except Exception as e:
    print("ERR wallet", repr(e)[:400])
