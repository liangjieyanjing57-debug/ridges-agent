import json, sys, statistics as st
d = json.load(open(sys.argv[1]))
print("head", d.get("head"), "fatal" if d.get("fatal") else "", "log errors", len(d.get("log", [])))
if d.get("fatal"): print(d["fatal"][-600:])
e = d.get("economics", {})
print("start_call_delay", e.get("start_call_delay"), "rate_limit", e.get("rate_limit"), "owner_cut", e.get("owner_cut"))
inst = d.get("instances", [])
print("instances with start", len(inst), "not started", len(d.get("not_started", [])), "pruned", sum(1 for i in inst if i["status"] == "pruned"))
ENTRIES = {"1h": 300, "12h": 3600, "1d": 7200, "3d": 21600}
EXITS = {"7d": 50400, "14d": 100800, "30d": 216000}
rows = []
for i in inst:
    pts = {int(k): v for k, v in (i.get("pts") or {}).items() if v and v.get("A")}
    price = {k: v["T"] / v["A"] for k, v in pts.items()}
    fin = i.get("final") or {}
    L = None
    if i["status"] == "pruned" and fin.get("A"):
        denom = (fin.get("A") or 0) + (fin.get("Pr") or 0) + (fin.get("S") or 0)
        L = fin["T"] / denom if denom else None
    r = {"netuid": i["netuid"], "reg": i["reg"], "start": i["start"], "lag_days": (i["start"] - i["reg"]) / 7200,
         "status": i["status"], "T1h": (pts.get(300) or {}).get("T"), "end": i["end"]}
    for en, eo in ENTRIES.items():
        if eo not in price:
            continue
        for ex, xo in EXITS.items():
            if xo in price:
                r[f"{en}->{ex}"] = price[xo] / price[eo]
            elif i["status"] == "pruned" and i["start"] + xo >= i["end"] and L:
                r[f"{en}->{ex}"] = L / price[eo]
    rows.append(r)
print("\nstart lag after registration (days): median", round(st.median([r["lag_days"] for r in rows]), 2) if rows else None,
      " range", (round(min(r["lag_days"] for r in rows), 2), round(max(r["lag_days"] for r in rows), 2)) if rows else None)
T1 = [r["T1h"] / 1e9 for r in rows if r.get("T1h")]
if T1:
    print("pool TAO 1h after start: median", round(st.median(T1), 1), "p25", round(sorted(T1)[len(T1)//4], 1), "p75", round(sorted(T1)[3*len(T1)//4], 1))
print("\nmultiplier in TAO terms (price only, dividends excluded)")
for en in ENTRIES:
    for ex in EXITS:
        k = f"{en}->{ex}"
        v = [r[k] for r in rows if k in r]
        if len(v) >= 3:
            g = 1.0
            for x in v: g *= x
            g = g ** (1 / len(v))
            print(f"  {k:9s} n={len(v):3d} median {st.median(v):5.2f}  mean {st.mean(v):5.2f}  geo {g:5.2f}  win {sum(1 for x in v if x > 1)}/{len(v)}  "
                  f"p10 {sorted(v)[len(v)//10]:5.2f} p90 {sorted(v)[(9*len(v))//10]:5.2f}")
json.dump(rows, open("launch_rows.json", "w"))
print("\nper subnet (1h entry):")
for r in sorted(rows, key=lambda r: r["start"]):
    print(f"  SN{r['netuid']:<4} {r['status']:6s} start_lag {r['lag_days']:5.2f}d  T1h {(r.get('T1h') or 0)/1e9:7.1f}  "
          + "  ".join(f"{k}:{r[k]:.2f}" for k in ('1h->7d', '1h->14d', '1h->30d') if k in r))
