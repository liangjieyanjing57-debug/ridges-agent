"""Read-only SN11 (TrajRL) capacity-market trend from the public signed statements at provider.trajrl.com.
Per sampled tempo: pool value, total unit-hours, price per unit-hour, providers, our hotkey's units and pay.
Output: stats/sn11_trend.json and "SN11TREND" lines on stdout.
"""
import json
import os
import urllib.request

API = "https://provider.trajrl.com/api/subnet/v1/tempo"
OURS = "5GguVFuW4r"


def get(url):
    try:
        r = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        with urllib.request.urlopen(r, timeout=40) as resp:
            return json.load(resp)
    except Exception as e:
        return {"_error": repr(e)[:200]}


def walk(o, found):
    """Collect dicts that look like supply/allocation entries (have a hotkey and muh or uusd)."""
    if isinstance(o, dict):
        hk = o.get("hotkey")
        if isinstance(hk, str) and hk.startswith("5"):
            found.append(o)
        for v in o.values():
            walk(v, found)
    elif isinstance(o, list):
        for v in o:
            walk(v, found)


def summarize(doc):
    st = doc
    if isinstance(doc.get("result_json"), str):
        try:
            st = json.loads(doc["result_json"])
        except Exception:
            st = doc
    return summarize_result(st, doc)


def summarize_result(st, doc):
    out = {"tempo": st.get("tempo"), "rule": st.get("rule_version"), "end_ts": (st.get("window") or {}).get("end_ts")}
    em = st.get("emission") or {}
    out["value_uusd"] = em.get("value_uusd"); out["alpha_price_uusd"] = em.get("alpha_price_uusd")
    pr = st.get("prices") or []
    out["price_uusd"] = pr[0].get("price_uusd") if pr else None
    tot = 0; provs = 0; our_muh = None; our_alloc = None; per = []
    for a in st.get("accounts") or []:
        for h in a.get("hotkeys") or []:
            muh = sum(int(x.get("muh") or 0) for x in h.get("supply") or [])
            tot += muh
            if muh > 0:
                provs += 1
                per.append(muh)
            if str(h.get("hotkey", "")).startswith(OURS):
                our_muh = muh; our_alloc = h.get("alloc_uusd")
    out["total_muh"] = tot; out["providers"] = provs; out["our_muh"] = our_muh; out["our_pay_uusd"] = our_alloc
    out["recycle_uusd"] = (st.get("recycle") or {}).get("alloc_uusd")
    out["top_muh"] = sorted(per, reverse=True)[:5]
    return out


def _old_summarize(doc):
    st = doc.get("statement") if isinstance(doc.get("statement"), dict) else doc
    txt = json.dumps(st)
    out = {"tempo": st.get("tempo") or doc.get("tempo")}
    for k in ("value_uusd", "alpha_budget_rao", "alpha_price_uusd"):
        out[k] = None
    def find_key(o, key):
        if isinstance(o, dict):
            if key in o:
                return o[key]
            for v in o.values():
                r = find_key(v, key)
                if r is not None:
                    return r
        elif isinstance(o, list):
            for v in o:
                r = find_key(v, key)
                if r is not None:
                    return r
        return None
    for k in ("value_uusd", "alpha_budget_rao", "alpha_price_uusd", "start_ts", "end_ts", "total_muh", "rule"):
        out[k] = find_key(st, k)
    prices = find_key(st, "prices")
    out["price_uusd"] = prices[0].get("price_uusd") if isinstance(prices, list) and prices else None
    ents = []
    walk(st, ents)
    hk_muh = {}
    hk_pay = {}
    for e in ents:
        hk = e["hotkey"]
        muh = e.get("muh")
        if muh is None and isinstance(e.get("supply"), list):
            muh = sum(int(x.get("muh") or 0) for x in e["supply"])
        if isinstance(muh, (int, float)):
            hk_muh[hk] = max(hk_muh.get(hk, 0), muh)
        for pk in ("alloc_uusd", "base_uusd", "paid_uusd", "net_uusd"):
            if isinstance(e.get(pk), (int, float)):
                hk_pay[hk] = max(hk_pay.get(hk, 0), e[pk])
    out["providers"] = len(hk_muh) or len(set(e["hotkey"] for e in ents))
    out["sum_muh"] = sum(hk_muh.values())
    ours = [h for h in hk_muh if h.startswith(OURS)] or [h for h in hk_pay if h.startswith(OURS)]
    out["our_muh"] = hk_muh.get(ours[0]) if ours else None
    out["our_pay_uusd"] = hk_pay.get(ours[0]) if ours else None
    out["len"] = len(txt)
    return out


def main():
    latest = get(f"{API}/latest")
    if "_error" in latest:
        print("SN11TREND error", latest["_error"])
        return
    s0 = summarize(latest)
    t0 = int(s0["tempo"])
    rows = [s0]
    step = int(os.environ.get("SN11_STEP", "6"))
    for k in range(1, 61):
        d = get(f"{API}/{t0 - k * step}")
        if "_error" in d:
            rows.append({"tempo": t0 - k * step, "err": d["_error"]})
            continue
        rows.append(summarize(d))
    os.makedirs("stats", exist_ok=True)
    with open("stats/sn11_trend.json", "w") as fh:
        json.dump({"rows": rows, "latest_raw_keys": list(latest.keys())}, fh)
    for r in rows:
        print("SN11TREND", json.dumps(r))


if __name__ == "__main__":
    main()
