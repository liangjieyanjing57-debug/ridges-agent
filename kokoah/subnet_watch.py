"""Compare today's subnet scan with the previous one and flag early-entry openings.

Inputs : stats/subnet_scan.json (today, from subnet_scan.py), prev.json (previous scan, may be missing)
Outputs: stats/subnet_watch.md (Japanese report), stats/subnet_watch.json (flags), and prints ALERTS=<n>

Flags (per subnet):
  NEW      : subnet registered within the last 7 days, or its name / registration changed since last scan
  PAYSTART : had <=1 paid miner last time, now >=2 paid miners (owner payee excluded by the scan)
  NEWCOMER : >=3 UIDs registered in the last 3 days are already paid, median >= $15/day
  RUSH     : >=30 UIDs inside the immunity period on a subnet with <30 paid miners (a launch rush, not farm churn)
  POOL     : TAO in the subnet's exchange pool (thin pools cannot absorb selling)
"""
import json
import os
import sys

TODAY = "stats/subnet_scan.json"
PREV = sys.argv[1] if len(sys.argv) > 1 else "prev.json"


def load(p):
    try:
        d = json.load(open(p))
        return {r["netuid"]: r for r in d.get("rows", []) if "err" not in r}, d
    except Exception:
        return {}, {}


def main():
    now, meta = load(TODAY)
    prev, _ = load(PREV)
    usd = meta.get("tao_usd") or 0
    out = []
    for n, r in sorted(now.items()):
        p = prev.get(n)
        flags = []
        age = r.get("net_reg_days")
        if (age is not None and age < 7) or (p and (p.get("name") != r.get("name") or (p.get("net_reg_days") or 0) > (age or 0) + 0.5)):
            flags.append("NEW")
        if p is not None and (p.get("miners_paid") or 0) <= 1 and (r.get("miners_paid") or 0) >= 2:
            flags.append("PAYSTART")
        cnt, med = (r.get("new_paid_lt3d") or [0, 0])[:2]
        if cnt >= 3 and (med or 0) >= 15:
            flags.append("NEWCOMER")
        if (r.get("immune_now") or 0) >= 30 and (r.get("miners_paid") or 0) < 30:  # skip flat-pay UID farms (constant churn)
            flags.append("RUSH")
        if not flags:
            continue
        pool = r.get("pool_tao_in") or 0
        out.append({
            "netuid": n, "name": r.get("name"), "flags": flags, "age_days": age,
            "paid": r.get("miners_paid"), "paid_prev": p.get("miners_paid") if p else None,
            "median_usd": r.get("median_paid_miner_usd_day"), "total_usd": r.get("miner_usd_day"),
            "newcomers": [cnt, med], "immune": r.get("immune_now"), "burn_usd": r.get("burn_usd"),
            "pool_tao": round(pool, 1), "pool_usd": round(pool * usd) if usd else None,
            "thin_pool": pool < 500,
            "desc": ((r.get("id") or {}).get("description") or "")[:120],
            "repo": (r.get("id") or {}).get("github_repo"),
        })

    def score(x):  # openings first: payments just started / newcomers paid, deep pool
        s = 0
        s += 3 if "PAYSTART" in x["flags"] else 0
        s += 3 if "NEWCOMER" in x["flags"] else 0
        s += 2 if "NEW" in x["flags"] else 0
        s += 1 if "RUSH" in x["flags"] else 0
        s -= 2 if x["thin_pool"] else 0
        return -s

    out.sort(key=score)
    json.dump({"block": meta.get("block"), "tao_usd": usd, "flags": out}, open("stats/subnet_watch.json", "w"), default=str)
    names = {"NEW": "新しい登録", "PAYSTART": "支払い開始", "NEWCOMER": "新規も受取中", "RUSH": "登録殺到"}
    lines = [f"# サブネット早期参入ウォッチ（ブロック {meta.get('block')}、TAO ${usd}）", "",
             "| SN | 名前 | 合図 | 受取人数（前回） | 1人の中央値/日 | 新規3日（人数・中央値） | 登録費 | 交換プール | 説明 |",
             "|---|---|---|---|---|---|---|---|---|"]
    for x in out:
        pool = f"{x['pool_tao']} TAO" + ("（薄い）" if x["thin_pool"] else "")
        lines.append(f"| {x['netuid']} | {x['name']} | {'・'.join(names[f] for f in x['flags'])} | {x['paid']}（{x['paid_prev']}） | "
                     f"${x['median_usd']} | {x['newcomers'][0]}人・${x['newcomers'][1]} | ${x['burn_usd']} | {pool} | {x['desc']} |")
    if not out:
        lines.append("| - | 該当なし | | | | | | | |")
    lines += ["", "合図の意味：新しい登録＝7日以内の登録か名前の変更／支払い開始＝前回1人以下→今回2人以上／新規も受取中＝3日以内の新規3人以上が中央値$15/日以上／登録殺到＝保護期間中が30人以上。交換プールが500 TAO未満は、報酬を売ると値段が崩れやすい。"]
    open("stats/subnet_watch.md", "w").write("\n".join(lines) + "\n")
    alerts = [x for x in out if ("PAYSTART" in x["flags"] or "NEWCOMER" in x["flags"] or "NEW" in x["flags"])]
    print(f"ALERTS={len(alerts)}")
    print("\n".join(lines[:40]))


if __name__ == "__main__":
    main()
