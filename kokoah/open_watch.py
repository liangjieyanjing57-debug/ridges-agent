"""Flag Bittensor subnets whose miner pay pool just opened, or that are still in their first days with few paid
participants. Reads stats/open_hist.jsonl (launch_history.py run with HIST_OFFSETS=0,1,3) and stats/subnet_scan.json
(for repo/description). Also checks the SN11 exit line from stats/sn11_trend.json.
Writes stats/open_watch.json and prints OPENWATCH / EARLYPOOL / SN11EXIT lines. Public data only, no keys."""
import json
import os
from collections import defaultdict

HIST = os.environ.get("OPEN_HIST", "stats/open_hist.jsonl")
MIN_POOL = 800          # USD/day paid to miners (not owner/burn)
SN11_EXIT = 0.022       # USD per unit-hour; below this the added servers lose money (cost ~0.019 + margin)


def load_rows():
    try:
        return [json.loads(l) for l in open(HIST)]
    except Exception as e:
        print("OPENWATCH no history:", repr(e)[:120])
        return []


def share(r):
    tot = r["miner_usd"] + r["burn_usd"]
    return r["miner_usd"] / tot if tot > 0 else 0.0


def top_share(r):
    tot = sum(c[1] for c in r["cks"]) or 1
    return r["cks"][0][1] / tot if r["cks"] else 1.0


def ident():
    try:
        rows = json.load(open("stats/subnet_scan.json"))["rows"]
        return {r["netuid"]: r for r in rows if "err" not in r}
    except Exception:
        return {}


def sn11_exit():
    try:
        t = json.load(open("stats/sn11_trend.json"))
        rows = t if isinstance(t, list) else t.get("rows", [])
        rows = [r for r in rows if isinstance(r, dict) and r.get("total_muh") and r.get("value_uusd")]
        rows.sort(key=lambda r: r["tempo"])
        last = rows[-2:]
        prices = [(r["value_uusd"] / 1e6) / (r["total_muh"] / 1000) for r in last]
        return {"tempos": [r["tempo"] for r in last], "price_per_uh": [round(p, 4) for p in prices],
                "exit_line": SN11_EXIT, "below_line_both": all(p < SN11_EXIT for p in prices)}
    except Exception as e:
        return {"err": repr(e)[:120]}


def main():
    rows = [r for r in load_rows() if "err" not in r]
    by = defaultdict(dict)
    for r in rows:
        by[r["netuid"]][r["t"]] = r
    ids = ident()
    opens, early = [], []
    for n, s in by.items():
        if 0 not in s:
            continue
        now = s[0]
        info = ids.get(n, {}).get("id", {})
        base = {"netuid": n, "name": now["name"], "pool_usd_day": now["miner_usd"], "burn_usd_day": now["burn_usd"],
                "coldkeys": now["n_ck"], "top_coldkeys": now["cks"][:5], "reg_cost_tao": now.get("burn_cost_tao"),
                "repo": info.get("github_repo"), "about": (info.get("description") or "")[:160]}
        for t in sorted(k for k in s if k > 0):
            old = s[t]
            new_subnet = old["reg_at"] != now["reg_at"]
            burn_to_pay = share(old) < 0.2 and share(now) >= 0.4
            one_to_many = old["n_ck"] <= 1 and now["n_ck"] >= 3 and top_share(now) <= 0.6
            if now["miner_usd"] >= MIN_POOL and (burn_to_pay or one_to_many or (new_subnet and now["n_ck"] >= 3)):
                opens.append(dict(base, since_days=t, how="new subnet" if new_subnet else
                                  ("burn->pay" if burn_to_pay else "1->many")))
                break
        # still early: few paid coldkeys sharing a real pool, most of them recently registered
        young = [c for c in now["cks"] if c[3] <= 14]
        if now["miner_usd"] >= MIN_POOL and 2 <= now["n_ck"] <= 10 and top_share(now) <= 0.6 and len(young) >= 2:
            early.append(dict(base, young_coldkeys=len(young)))
    out = {"opens": opens, "early_pools": sorted(early, key=lambda r: -r["pool_usd_day"]), "sn11": sn11_exit()}
    json.dump(out, open("stats/open_watch.json", "w"), default=str)
    for o in opens:
        print("OPENWATCH", json.dumps(o, ensure_ascii=False, default=str))
    for e in out["early_pools"]:
        print("EARLYPOOL", json.dumps(e, ensure_ascii=False, default=str))
    print("SN11EXIT", json.dumps(out["sn11"]))
    print(f"OPENWATCH done opens={len(opens)} early={len(early)}")


main()
