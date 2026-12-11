"""Compare today's subnet scan with the previous one and flag early-entry openings.

Inputs : stats/subnet_scan.json (today, from subnet_scan.py), prev.json (previous scan, may be missing)
Outputs: stats/subnet_watch.md (Japanese report), stats/subnet_watch.json (flags), and prints ALERTS=<n>

Flags (per subnet):
  NEW      : subnet registered within the last 7 days, or its name / registration changed since last scan
  PAYSTART : had <=1 paid miner last time, now >=2 paid miners (owner payee excluded by the scan),
             or payees jumped sharply (at least doubled and +10, e.g. 3 -> 21)
  NEWCOMER : >=3 UIDs registered in the last 3 days are already paid, median >= NEWCOMER_MIN_USD/day
  (payee counts ignore dust: only UIDs earning >= $1/day count as paid)
  RUSH     : >=30 UIDs inside the immunity period on a subnet with <30 paid miners (a launch rush, not farm churn)
  POOL     : TAO in the subnet's exchange pool (thin pools cannot absorb selling)
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from target import NEWCOMER_MIN_USD, TARGET_JPY_DAY, newcomer_signal, paid_count, paid_jump, uids_needed, usd_jpy  # noqa: E402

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
    rate = usd_jpy()
    out = []
    for n, r in sorted(now.items()):
        p = prev.get(n)
        flags = []
        age = r.get("net_reg_days")
        if (age is not None and age < 7) or (p and (p.get("name") != r.get("name") or (p.get("net_reg_days") or 0) > (age or 0) + 0.5)):
            flags.append("NEW")
        pc_now, pc_prev = paid_count(r), (paid_count(p) if p is not None else None)
        if p is not None and ((pc_prev <= 1 and pc_now >= 2) or paid_jump(pc_prev, pc_now)):
            flags.append("PAYSTART")
        cnt, med = (r.get("new_paid_lt3d") or [0, 0])[:2]
        if newcomer_signal(r):
            flags.append("NEWCOMER")
        if (r.get("immune_now") or 0) >= 30 and (r.get("miners_paid") or 0) < 30:  # skip flat-pay UID farms (constant churn)
            flags.append("RUSH")
        if not flags:
            continue
        pool = r.get("pool_tao_in") or 0
        need, need_burn, basis = uids_needed(r, rate)
        out.append({
            "uids_for_target": need, "burn_for_target_usd": need_burn, "per_uid_basis": basis,
            "netuid": n, "name": r.get("name"), "flags": flags, "age_days": age,
            "paid": pc_now, "paid_prev": pc_prev,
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
        s -= 1 if x["thin_pool"] else 0  # flagged, never excluded
        n = x["uids_for_target"]
        s += 2 if n is not None and n <= 5 else 1 if n is not None and n <= 15 else 0
        return -s

    out.sort(key=score)
    json.dump({"block": meta.get("block"), "tao_usd": usd, "flags": out}, open("stats/subnet_watch.json", "w"), default=str)
    names = {"NEW": "新しい登録", "PAYSTART": "支払い開始", "NEWCOMER": "新規も受取中", "RUSH": "登録殺到"}
    lines = [f"# サブネット早期参入ウォッチ（ブロック {meta.get('block')}、TAO ${usd}）", "",
             "| SN | 名前 | 合図 | 受取人数・$1/日以上（前回） | 1人の中央値/日 | 新規3日（人数・中央値） | 登録費 | 1日2万円に要る枠数（登録費合計） | 交換プール | 説明 |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for x in out:
        pool = f"{x['pool_tao']} TAO" + ("（薄い）" if x["thin_pool"] else "")
        need = "—" if x["uids_for_target"] is None else f"{x['uids_for_target']}枠（${x['burn_for_target_usd']}）"
        lines.append(f"| {x['netuid']} | {x['name']} | {'・'.join(names[f] for f in x['flags'])} | {x['paid']}（{x['paid_prev']}） | "
                     f"${x['median_usd']} | {x['newcomers'][0]}人・${x['newcomers'][1]} | ${x['burn_usd']} | {need} | {pool} | {x['desc']} |")
    if not out:
        lines.append("| - | 該当なし | | | | | | | | |")
    lines += ["", "合図の意味：新しい登録＝7日以内の登録か名前の変更／支払い開始＝前回1人以下→今回2人以上、または受取人が2倍以上かつ10人以上増加／新規も受取中＝3日以内の新規3人以上が中央値$" + f"{NEWCOMER_MIN_USD:g}" + "/日以上／登録殺到＝保護期間中が30人以上。交換プールが500 TAO未満は「薄い」と印を付けるだけで除外しない（報酬を売ると値段が崩れやすい）。要る枠数＝"
              f"{TARGET_JPY_DAY:,}円/日（$1＝{rate:.1f}円）÷ 1枠の稼ぎ（新規が3人以上受け取っていれば新規の中央値、なければ全体の中央値）。登録費・API代・サーバー代は引いていない下限。"]
    open("stats/subnet_watch.md", "w").write("\n".join(lines) + "\n")
    alerts = [x for x in out if ("PAYSTART" in x["flags"] or "NEWCOMER" in x["flags"] or "NEW" in x["flags"])]
    print(f"ALERTS={len(alerts)}")
    print("\n".join(lines[:40]))


if __name__ == "__main__":
    main()
