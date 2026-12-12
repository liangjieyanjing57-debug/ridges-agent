"""SN33 check for the scheduled monitor (read-only).

1. Our own SN33 slots (coldkey prefix CK_PREFIX): age, emission per tempo and $/day.
2. Whether validators are actually scoring miners: compare each validator's weight on the same
   occupant between the newest snapshot and one taken at least MIN_GAP_H hours earlier. If every
   weight only moved by renormalisation (all ratios within FROZEN_TOL of the median ratio), that
   validator's scores are frozen, i.e. it is not scoring anyone (no tasks are being sent).

Data: stats/latest.tgz snapshots on the kokoah-paper-data branch (written by kokoah-stats workflow,
which runs kokoah/sn33_diag.py and kokoah/wallet_check.py).
"""
import io
import json
import statistics as st
import subprocess
import tarfile

BRANCH = "origin/kokoah-paper-data"
MIN_GAP_H = 3.0
FROZEN_TOL = 0.03
CK_PREFIX = "5EqJSj"


def sh(*args):
    return subprocess.run(args, capture_output=True, check=True).stdout


def load(commit):
    raw = sh("git", "show", f"{commit}:stats/latest.tgz")
    out = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
        for m in tf.getmembers():
            name = m.name.split("/")[-1]
            if name in ("sn33_diag.json", "wallet.json", "coingecko.json"):
                out[name] = json.load(tf.extractfile(m))
    return out


def main():
    subprocess.run(["git", "fetch", "-q", "origin", "kokoah-paper-data"], check=False)
    commits = sh("git", "log", "--format=%h", "-n", "40", BRANCH, "--", "stats/latest.tgz").decode().split()
    snaps = []
    for c in commits:
        try:
            d = load(c)
        except Exception:
            continue
        if "sn33_diag.json" in d:
            snaps.append((c, d))
    if not snaps:
        print("SN33CHECK no snapshots with sn33_diag.json yet")
        return
    c_new, new = snaps[0]
    A = new["sn33_diag.json"]
    res = {"block": A["block"]}

    # 1. our slots
    w = new.get("wallet.json", {})
    p33 = w.get("p33")
    tao_usd = None
    cg = new.get("coingecko.json") or {}
    try:
        tao_usd = float(cg["bittensor"]["usd"])
    except Exception:
        tao_usd = w.get("tao_usd") or None
    mine = [r for r in A.get("recent", []) if r.get("mine")]
    res["our_slots"] = []
    for r in mine:
        em = r["em"] / 1e9
        usd = em * 20 * p33 * tao_usd if (p33 and tao_usd) else None
        res["our_slots"].append({"uid": r["uid"], "age_h": r["age_h"], "alpha_per_tempo": round(em, 3),
                                 "usd_day": round(usd, 2) if usd else None})
    res["sn33_burn_tao"] = w.get("sn33_burn")
    res["free_tao"] = w.get("free_tao")
    res["sn11_alpha"] = (w.get("sn11_alpha_stake_on_hotkey") or 0) / 1e9
    # SN11 reward measured from the chain (last tempo's emission x 20 tempos/day), as a cross-check
    # of monitor.py's unit-price based estimate.
    e11 = (w.get("sn11_emission_per_tempo") or 0) / 1e9
    p11 = w.get("p11")
    if e11 and p11 and tao_usd:
        res["sn11_chain_usd_day"] = round(e11 * 20 * p11 * tao_usd, 2)
    res["tao_usd"] = tao_usd

    # 2. are validators scoring?
    old = None
    for c, d in snaps[1:]:
        if (A["block"] - d["sn33_diag.json"]["block"]) * 12 / 3600 >= MIN_GAP_H:
            old = (c, d)
            break
    if old is None:
        res["freeze"] = "no snapshot at least %.0fh older yet" % MIN_GAP_H
    else:
        B = old[1]["sn33_diag.json"]
        gap_h = (A["block"] - B["block"]) * 12 / 3600
        ageA = {r["uid"]: r["age_h"] for r in A.get("recent", [])}
        ageB = {r["uid"]: r["age_h"] for r in B.get("recent", [])}
        WA, WB = A.get("weights_for_recent", {}), B.get("weights_for_recent", {})
        per_v = {}
        for v, row in WA.items():
            ratios = []
            for u, wa in row.items():
                ui = int(u)
                wb = WB.get(v, {}).get(u)
                if not wa or not wb or ui not in ageA or ui not in ageB:
                    continue
                if abs((ageA[ui] - ageB[ui]) - gap_h) > 0.5:
                    continue  # occupant changed
                ratios.append(wa / wb)
            if len(ratios) >= 10:
                med = st.median(ratios)
                moved = sum(1 for x in ratios if abs(x / med - 1) > FROZEN_TOL)
                per_v[v] = {"n": len(ratios), "moved": moved, "frozen": moved == 0}
        # a validator that is not frozen may simply copy a frozen one (its new row matches that row)
        frozen_ids = [v for v, x in per_v.items() if x["frozen"]]
        for v, x in per_v.items():
            if x["frozen"]:
                continue
            for f in frozen_ids:
                common = [u for u in WA.get(v, {}) if WA[v][u] and WA.get(f, {}).get(u)]
                if len(common) < 10:
                    continue
                close = sum(1 for u in common if abs(WA[v][u] / WA[f][u] - 1) <= FROZEN_TOL)
                if close >= 0.9 * len(common):
                    x["copies"] = f
                    break
        res["freeze"] = {"gap_h": round(gap_h, 1), "validators": per_v,
                         "all_frozen": bool(per_v) and all(x["frozen"] or x.get("copies") for x in per_v.values())}
    print("SN33CHECK", json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
