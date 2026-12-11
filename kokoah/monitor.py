"""Twice-daily monitor for the plan agreed with the user (2026-12-11):
  1. Keep SN11 (TrajectoryRL) running while it pays.
  2. Leave SN11 when total units > 4,000 or net < JPY 8,000/day -> switch to an SN33 (ReadyAI) multi-UID operation.
  3. If the daily subnet watch finds an opening that beats SN33 per yen, move the capital there.

Run from the repo root after `git fetch origin kokoah-paper-data` (the script fetches it too).
Reads only data the kokoah-stats / subnet-watch workflows saved. Read-only, no keys.
Prints a Markdown summary (Japanese labels) and writes monitor_out.json.
"""
import ast
import glob
import io
import json
import os
import statistics as S
import subprocess
import sys
import tarfile

BR = "origin/kokoah-paper-data"
FULL_MUH = 113082          # our 94-unit server, milli-unit-hours per tempo
MUH_PER_UNIT = 1203.0
TEMPOS_PER_DAY = 19.94
SERVER_USD_DAY = 1.727 * 24  # server + public IP
REG_BLOCK = 9678213        # our SN11 registration block (changes only if we were deregistered)
EXIT_UNITS = 4000
EXIT_NET_JPY = 8000
FARM_UIDS = 48             # SN33 plan size
LLM_USD_UID_DAY = (0.3, 1.0)
FARM_SERVER_USD_DAY = 2.0


def sh(*a):
    return subprocess.run(a, capture_output=True, check=False).stdout


def tgz_members(path_in_branch, names):
    raw = sh("git", "show", f"{BR}:{path_in_branch}")
    out = {}
    if not raw:
        return out
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as t:
            for n in names:
                try:
                    out[n] = json.load(t.extractfile(f"stats/{n}"))
                except Exception:
                    pass
    except Exception:
        pass
    return out


def main():
    subprocess.run(["git", "fetch", "-q", "origin", "kokoah-paper-data"], check=False)
    L = tgz_members("stats/latest.tgz", ["sn39_chain.json", "sn11_tempos.json", "coingecko.json", "subnet_scan.json", "uid_watch.json"])
    chain, tempos, cg, scan = L.get("sn39_chain.json", {}), L.get("sn11_tempos.json", []), L.get("coingecko.json", {}), L.get("subnet_scan.json", {})
    tao_usd = float((cg.get("bittensor") or {}).get("usd") or scan.get("tao_usd") or 0)
    tao_jpy = float((cg.get("bittensor") or {}).get("jpy") or 0)
    jpy = tao_jpy / tao_usd if tao_usd and tao_jpy else 160.0
    out = {"block": chain.get("block"), "tao_usd": tao_usd, "usd_jpy": round(jpy, 2), "flags": []}

    # ---------- SN11 ----------
    ts = sorted([t for t in tempos if t.get("my_alloc_uusd") is not None], key=lambda t: t["tempo"])
    rows = []
    for t in ts:
        units = t["total_muh"] / MUH_PER_UNIT
        reward = t["my_alloc_uusd"] / 1e6 * TEMPOS_PER_DAY
        rows.append({"tempo": t["tempo"], "end_ts": t["window"]["end_ts"], "providers": t["hotkeys"], "units": round(units),
                     "others_units": round((t["total_muh"] - (t["my_muh"] or 0)) / MUH_PER_UNIT),
                     "price_unit_h": t["prices"][0]["price_uusd"] / 1e6, "my_pct": round(100 * (t["my_muh"] or 0) / FULL_MUH, 1),
                     "reward_usd_day": round(reward, 2), "net_jpy_day": round((reward - SERVER_USD_DAY) * jpy)})
    last = rows[-1] if rows else {}
    day = [r for r in rows if rows and r["end_ts"] >= rows[-1]["end_ts"] - 86400]
    avg_units = round(S.mean(r["units"] for r in day)) if day else None
    avg_net = round(S.mean(r["net_jpy_day"] for r in day)) if day else None
    stake_a = int(float(chain.get("sn11_alpha_stake") or 0)) / 1e9
    tpa = float(chain.get("sn11_tao_per_alpha") or 0)
    em_a = int(float(chain.get("sn11_emission") or 0)) / 1e9
    try:
        pr = ast.literal_eval(chain.get("sn11_prune") or "{}") if isinstance(chain.get("sn11_prune"), str) else (chain.get("sn11_prune") or {})
    except Exception:
        pr = {}
    sn11 = {"latest": last, "avg24_units": avg_units, "avg24_net_jpy": avg_net, "stake_alpha": round(stake_a, 2),
            "stake_jpy": round(stake_a * tpa * tao_jpy) if tao_jpy else None, "chain_alpha_per_tempo": round(em_a, 3),
            "incentive": chain.get("sn11_incentives"), "uid": chain.get("sn11_uid"), "reg_block": chain.get("sn11_block_at_registration"),
            "rank": pr.get("my_rank_desc"), "zero_nonimmune": pr.get("zero_emission_nonimmune")}
    out["sn11"] = sn11
    if last and (last["units"] > EXIT_UNITS or (avg_units or 0) > EXIT_UNITS):
        out["flags"].append("SN11_EXIT_UNITS")
    if last and (last["net_jpy_day"] < EXIT_NET_JPY and (avg_net or 0) < EXIT_NET_JPY):
        out["flags"].append("SN11_EXIT_NET")
    if str(sn11["reg_block"]) != str(REG_BLOCK) or sn11["uid"] in (None, "None"):
        out["flags"].append("SN11_DEREGISTERED?")
    if em_a < 0.5:
        out["flags"].append("SN11_ZERO_EMISSION(server down?)")
    # our supply short in >=2 consecutive tempos while the others did not drop >=2%
    alone = 0
    for a, b in zip(rows, rows[1:]):
        if b["my_pct"] < 100 and b["others_units"] >= 0.98 * a["others_units"]:
            alone += 1
            if alone >= 2:
                out["flags"].append("SN11_OUR_SUPPLY_SHORT(check status)")
                break
        else:
            alone = 0

    # ---------- SN33 ----------
    R = {r["netuid"]: r for r in scan.get("rows", []) if "err" not in r}
    r33 = R.get(33, {})
    snaps = {}
    for p in sh("git", "ls-tree", "-r", "--name-only", BR, "runs/").decode().split():
        if p.startswith("runs/stats-") and p >= "runs/stats-2026-12-10-0849":
            u = tgz_members(p, ["uid_watch.json"]).get("uid_watch.json")
            if u and "33" in u.get("nets", {}):
                snaps[u["block"]] = u
    if L.get("uid_watch.json"):
        snaps[L["uid_watch.json"]["block"]] = L["uid_watch.json"]
    snaps = [snaps[b] for b in sorted(snaps)]
    sn33 = {"burn_usd": r33.get("burn_usd"), "median_usd": r33.get("median_paid_miner_usd_day"), "pool_total_usd_day": r33.get("miner_usd_day"),
            "newcomers_3d": r33.get("new_paid_lt3d"), "paid": r33.get("miners_paid"), "top_coldkeys": (r33.get("top_coldkeys") or [])[:3],
            "snapshots": len(snaps)}
    if len(snaps) >= 2:
        B0, B1 = snaps[0]["block"], snaps[-1]["block"]
        n = snaps[-1]["nets"]["33"]
        tempo = n["tempo"]
        a_usd = n["alpha_tao"] * tao_usd
        life = {}
        for s in snaps:
            for uid, hk, ck, reg, em, inc in s["nets"]["33"]["uids"]:
                life.setdefault((hk, reg), []).append((s["block"], em))
        pruned = [(k, v) for k, v in life.items() if k[1] <= B0 and v[-1][0] < B1]
        newer = [(k, v) for k, v in life.items() if k[1] > B0]
        if pruned:
            L_h = [(v[-1][0] - k[1]) * 12 / 3600 for k, v in pruned]
            E = [S.mean(e for _, e in v) * a_usd * (7200 / (tempo + 1)) * (h / 24) for (k, v), h in zip(pruned, L_h)]
            sn33.update({"window_h": round((B1 - B0) * 12 / 3600, 1), "pruned": len(pruned), "life_h_median": round(S.median(L_h), 1),
                         "life_earn_usd_median": round(S.median(E), 2)})
        if newer:
            rates = [v[-1][1] * a_usd * (7200 / (tempo + 1)) for k, v in newer]
            sn33["new_rate_usd_median"] = round(S.median(rates), 2)
            sn33["new_regs_per_day"] = round(len(newer) / max((B1 - B0) * 12 / 86400, 0.01), 1)
        life_d = (sn33.get("life_h_median") or 24) / 24
        rate = sn33.get("new_rate_usd_median") or (r33.get("new_paid_lt3d") or [0, 0])[1] or 0
        burn = r33.get("burn_usd") or 0
        gross = FARM_UIDS * rate
        regs = FARM_UIDS / max(life_d, 0.5) * burn
        lo = gross - regs - FARM_UIDS * LLM_USD_UID_DAY[1] - FARM_SERVER_USD_DAY
        hi = gross - regs - FARM_UIDS * LLM_USD_UID_DAY[0] - FARM_SERVER_USD_DAY
        sn33["farm48_net_jpy_day"] = [round(lo * jpy), round(hi * jpy)]
    out["sn33"] = sn33

    # ---------- early-entry openings ----------
    reports = sorted(p for p in sh("git", "ls-tree", "-r", "--name-only", BR, "watch/").decode().split() if p.startswith("watch/report-"))
    opens = []
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from target import newcomer_signal, uids_needed
    for x in R.values():
        cnt, med = (x.get("new_paid_lt3d") or [0, 0])[:2]
        pool = x.get("pool_tao_in") or 0
        if x["netuid"] in (11, 33):
            continue
        if newcomer_signal(x):  # thin pools are kept and marked, not dropped
            need, need_burn, basis = uids_needed(x, jpy)
            opens.append({"netuid": x["netuid"], "name": x.get("name"), "newcomers": cnt, "newcomer_usd_day": med, "paid": x.get("miners_paid"),
                          "uids_for_20k_jpy": need, "burn_for_20k_usd": need_burn, "burn_usd": x.get("burn_usd"),
                          "pool_tao": round(pool), "thin_pool": pool < 500,
                          "desc": ((x.get("id") or {}).get("description") or "")[:80]})
    opens.sort(key=lambda o: (o["uids_for_20k_jpy"] or 10 ** 9))
    out["openings"] = opens[:8]
    out["latest_watch_report"] = reports[-1] if reports else None
    json.dump(out, open("monitor_out.json", "w"), ensure_ascii=False, indent=1, default=str)

    # ---------- print ----------
    s = sn11
    print(f"# monitor  block {out['block']}  TAO ${tao_usd}  $1=¥{out['usd_jpy']}")
    print(f"flags: {out['flags'] or 'none'}")
    if last:
        print(f"SN11 latest tempo {last['tempo']}: providers {last['providers']}, units {last['units']}, price/unit-h ${last['price_unit_h']:.4f}, "
              f"our supply {last['my_pct']}%, reward ${last['reward_usd_day']}/day, net ¥{last['net_jpy_day']}/day")
    print(f"SN11 24h avg: units {avg_units}, net ¥{avg_net}/day | exit if units>{EXIT_UNITS} or net<¥{EXIT_NET_JPY}")
    print(f"SN11 chain: uid {s['uid']} reg_block {s['reg_block']} rank {s['rank']} zero_nonimmune {s['zero_nonimmune']} "
          f"alpha/tempo {s['chain_alpha_per_tempo']} incentive {s['incentive']} stake {s['stake_alpha']}α ≈ ¥{s['stake_jpy']}")
    print("SN11 last 8 tempos (tempo, providers, units, others, our%, net¥/day):")
    for r in rows[-8:]:
        print(f"  {r['tempo']} {r['providers']} {r['units']} {r['others_units']} {r['my_pct']} {r['net_jpy_day']}")
    print(f"SN33: {json.dumps(sn33, ensure_ascii=False, default=str)}")
    print(f"openings (newcomers>=3 paid, median>=$8/day; sorted by UIDs needed for ¥20,000/day gross; thin pools marked): {json.dumps(out['openings'], ensure_ascii=False)}")
    print(f"latest daily watch report: {out['latest_watch_report']}")


if __name__ == "__main__":
    main()
