import json, sys, statistics as st
d = json.load(open(sys.argv[1]))
print("head", d.get("head"), "fatal" if d.get("fatal") else "", "log errors", len(d.get("log", [])))
if d.get("fatal"): print(d["fatal"][-600:])
ev = d.get("events", [])
print("events", len(ev))
cnt = {}
for e in sorted(ev, key=lambda e: e["X"]):
    s = e.get("snaps") or {}
    def rr(l):
        c = (s.get(str(l)) or s.get(l) or {}).get("calc") or {}
        return c.get("ratio"), c.get("rule"), c.get("S_estimated")
    r1, rule, est = rr(1)
    r1d, _, _ = rr(7200); r3d, _, _ = rr(21600); r7d, _, _ = rr(50400)
    k7 = (e.get("rank_7d") or {}).get("rank"); k1 = (e.get("rank_1") or {}).get("rank")
    f = lambda x: f"{x:5.2f}" if isinstance(x, (int, float)) else "  -  "
    print(f"X {e['X']} SN{e['netuid']:<4} pred_reg {e['pred_reg']:>8} rule {rule or '-':7s}{'*' if est else ' '} ratio 7d {f(r7d)} 3d {f(r3d)} 1d {f(r1d)} 1blk {f(r1)}  rank@7d {k7} rank@X {k1}")
    for lab, x in (("r7d", r7d), ("r3d", r3d), ("r1", r1)):
        if isinstance(x, (int, float)):
            cnt.setdefault(lab, []).append(x)
for lab, v in cnt.items():
    print(f"{lab}: n={len(v)} median {st.median(v):.2f} max {max(v):.2f} >1.05: {sum(1 for x in v if x > 1.05)} >1.2: {sum(1 for x in v if x > 1.2)}")
print("\npayout validation (actual balance change vs predicted):")
for e in ev:
    for v in e.get("validation") or []:
        if v.get("err"):
            print("  err", v["err"][:150]); continue
        b0 = v.get("bal_before"); a = v.get("after") or {}; p = v.get("predicted")
        deltas = {k: (a[k] - b0) / 1e9 for k in a if isinstance(a[k], (int, float)) and isinstance(b0, (int, float))}
        print(f"  SN{e['netuid']} X {e['X']} stake {(v.get('stake') or 0)/1e9:,.1f} alpha  predicted {p/1e9 if p else None}  actual Δ {deltas}")
