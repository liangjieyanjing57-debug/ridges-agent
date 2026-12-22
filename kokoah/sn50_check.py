"""SN50 check for the scheduled monitor (read-only): prints one SN50CHECK line.

From the newest stats/latest.tgz on the kokoah-paper-data branch (kokoah-stats workflow):
- wallet.json (chain): our SN50 UID, age, emission per tempo, alpha accumulated on the hotkey, alpha price
- sn50_bx.json (validator's public bucket): BX credit / debt / ramp per pot, weight and rank, push coverage
- coingecko.json: TAO in USD and JPY
"""
import io
import json
import subprocess
import tarfile

BRANCH = "origin/kokoah-paper-data"
NAMES = ("wallet.json", "coingecko.json", "sn50_bx.json")


def load_latest():
    subprocess.run(["git", "fetch", "-q", "origin", "kokoah-paper-data"], check=False)
    raw = subprocess.run(["git", "show", f"{BRANCH}:stats/latest.tgz"], capture_output=True, check=True).stdout
    out = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
        for m in tf.getmembers():
            name = m.name.split("/")[-1]
            if name in NAMES:
                out[name] = json.load(tf.extractfile(m))
    return out


# Scoring rules as read in the official scoring code on 2026-12-22 (bx / bx_density / bx_data), as they appear in blocks_meta.
RULES_READ_2026_12_22 = {"value_fn": "mixture", "absent_fit": "median", "min_fit_share": 0.041667, "pub_min_fit_share": 0.5,
                         "recent_fit_share": 0.5, "thin_eval_share": 0.5, "lam_pub": 1000.0, "mix_iters": "2000/800",
                         "nco": 2048.0, "spec_sigma": True}
ROWS_FIT_READ_2026_12_22 = {"1h": 5737, "24h_crypto": 1307, "24h_eq": 2088}


def load_prev():
    """sn50_bx.json of the stats snapshot before the newest one (None if unavailable)."""
    try:
        hs = subprocess.run(["git", "log", "--format=%h", "-2", BRANCH, "--", "stats/latest.tgz"], capture_output=True,
                            text=True, check=True).stdout.split()
        if len(hs) < 2:
            return None
        raw = subprocess.run(["git", "show", f"{hs[1]}:stats/latest.tgz"], capture_output=True, check=True).stdout
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
            for m in tf.getmembers():
                if m.name.split("/")[-1] == "sn50_bx.json":
                    return json.load(tf.extractfile(m))
    except Exception:
        return None
    return None


def _same(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(float(a) - float(b)) <= 1e-6 * max(1.0, abs(float(b)))
    return str(a).lower() == str(b).lower()


def rules_check(bx, prev):
    """{now, changed_vs_prev, differs_from_read_2026_12_22, err}: scoring settings of each pot's newest scored block."""
    now = (bx or {}).get("rules")
    res = {"now": now, "changed_vs_prev": [], "differs_from_read_2026_12_22": []}
    if not now:
        res["err"] = (bx or {}).get("rules_err") or "no rules in sn50_bx.json"
        return res
    before = (prev or {}).get("rules") or {}
    for pot, r in now.items():
        ref = dict(RULES_READ_2026_12_22, rows_fit=ROWS_FIT_READ_2026_12_22.get(pot))
        for k, v in ref.items():
            if v is not None and not _same(r.get(k), v):
                res["differs_from_read_2026_12_22"].append(f"{pot}.{k}: {r.get(k)} (read: {v})")
        pb = before.get(pot)
        if pb:
            for k in list(RULES_READ_2026_12_22) + ["rows_fit"]:
                if not _same(r.get(k), pb.get(k)):
                    res["changed_vs_prev"].append(f"{pot}.{k}: {pb.get(k)} -> {r.get(k)}")
            if set(r.get("final_override_last12") or []) - set(pb.get("final_override_last12") or []):
                res["changed_vs_prev"].append(f"{pot}.final_override new: {sorted(set(r['final_override_last12']) - set(pb.get('final_override_last12') or []))}")
    if not before:
        res["prev"] = "no previous rules snapshot (first run with rules)"
    return res


def summarise(d):
    w, cg, bx = d.get("wallet.json", {}), d.get("coingecko.json", {}), d.get("sn50_bx.json", {})
    res = {"missing": [n for n in NAMES if n not in d]}
    try:
        tao_usd = float(cg["bittensor"]["usd"])
        tao_jpy = float(cg["bittensor"]["jpy"])
    except Exception:
        tao_usd = w.get("tao_usd") or None
        tao_jpy = None
    p50 = w.get("p50")
    res.update({"tao_usd": tao_usd, "tao_jpy": tao_jpy, "p50_tao": p50})
    if "sn50_err" in w:
        res["chain_err"] = w["sn50_err"]
    res["uid"] = w.get("sn50_uid", "unknown")
    res["age_d"] = w.get("sn50_age_d")
    em = (w.get("sn50_emission_per_tempo") or 0) / 1e9
    a_hk = (w.get("sn50_alpha_stake_on_hotkey") or 0) / 1e9
    res["chain_alpha_per_day"] = round(em * 20, 4)
    if p50 and tao_usd:
        res["chain_usd_day"] = round(em * 20 * p50 * tao_usd, 2)
    if p50 and tao_jpy:
        res["chain_jpy_day"] = round(em * 20 * p50 * tao_jpy)
        res["alpha_on_hotkey_jpy"] = round(a_hk * p50 * tao_jpy)
    res["alpha_on_hotkey"] = round(a_hk, 4)
    tot = (w.get("sn50_miner_emission_per_tempo_total") or 0) / 1e9
    res["miner_alpha_per_day_total"] = round(tot * 20, 2)
    if p50 and tao_jpy and tot:
        res["jpy_day_per_1pct_weight"] = round(tot * 20 * 0.01 * p50 * tao_jpy)
    row = bx.get("bx_row") or {}
    res["bx"] = {"weight": row.get("bx_weight"), "credit_trailing": row.get("credit_trailing"), "debt": row.get("debt"),
                 "ramp": row.get("ramp"), "applied_weight": row.get("applied_weight"), "rank": bx.get("rank"),
                 "n_rows": bx.get("n_rows"), "n_weight_over_0.001": bx.get("n_weight_over_0.001"),
                 "weight_rank_14": bx.get("weight_rank_14"),
                 "as_of": (bx.get("bx_leaderboard_meta") or {}).get("data_as_of_utc")}
    if res.get("jpy_day_per_1pct_weight") and bx.get("weight_rank_14"):
        res["bx"]["jpy_day_at_rank_14"] = round(res["jpy_day_per_1pct_weight"] * bx["weight_rank_14"] * 100)
    res["pot_leaders"] = bx.get("pot_leaders")
    res["overall_top3_contribution"] = bx.get("overall_top3_contribution")
    res["pots"] = [{k: r.get(k) for k in ("pot", "credit_trailing", "debt", "v", "ramp", "pot_weight", "contribution",
                                          "final_weight")} for r in bx.get("pot_rows") or []]
    res["push_coverage_1h_60min"] = bx.get("push_coverage_1h_60min")
    for k in ("bx_leaderboard_err", "pot_credit_err", "coverage_err", "our_blocks_err", "live_model_err"):
        if k in bx:
            res[k] = bx[k]
    return res


if __name__ == "__main__":
    latest = load_latest()
    print("SN50CHECK", json.dumps(summarise(latest), ensure_ascii=False, default=str))
    b = latest.get("sn50_bx.json") or {}
    print("SN50MODEL", json.dumps({"our_blocks": b.get("our_blocks"), "live_model": b.get("live_model")}, ensure_ascii=False, default=str))
    print("SN50RULES", json.dumps(rules_check(latest.get("sn50_bx.json"), load_prev()), ensure_ascii=False, default=str))
