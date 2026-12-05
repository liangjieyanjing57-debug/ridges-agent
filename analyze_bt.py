"""Analyse stake backtest output: net TAO multiplier for a small staker in new subnets."""
import json
import sys
import statistics as st

d = json.load(open(sys.argv[1]))
TAKE = 0.18
print("head", d.get("head"))
rows = []
for n, v in sorted(d["subnets"].items(), key=lambda kv: int(kv[0])):
    ser = [r for r in v["series"] if "error" not in r and r.get("alpha_in")]
    if len(ser) < 3:
        print("SN", n, "too few points", len(v["series"]), [r.get("error") for r in v["series"]][:2])
        continue
    P = [r["tao_in"] / r["alpha_in"] for r in ser]
    Y = []
    for r in ser:
        tpd = 7200 / (r["tempo"] + 1)
        Y.append((r["v_div"] / r["v_stake"]) * tpd if r["v_stake"] else 0.0)
    def mult(i0, i1):
        g = 1.0
        for k in range(i0, i1):
            g *= 1 + (1 - TAKE) * Y[k]
        return g * P[i1] / P[i0], g, P[i1] / P[i0]
    last = len(ser) - 1
    out = {"n": int(n), "days": last, "p0": P[0], "plast": P[last], "y0": Y[0], "y7": Y[min(7, last)], "ylast": Y[last]}
    for d0 in (0, 1, 3):
        for h in (7, 14, 30):
            if d0 + h <= last:
                out[f"m{d0}_{h}"] = mult(d0, d0 + h)
        if d0 < last:
            out[f"m{d0}_now"] = mult(d0, last)
    rows.append(out)

def fmt(t):
    return "  -   " if t is None else f"{t[0]:5.2f}x"
print(f"{'SN':>4} {'days':>4} {'yield d0':>9} {'d7':>7} {'now':>7} {'price now/start':>15}  stake@d0: 7d    14d    30d    to-now | stake@d1 to-now | stake@d3 to-now")
for r in rows:
    print(f"{r['n']:>4} {r['days']:>4} {100*r['y0']:8.1f}% {100*r['y7']:6.1f}% {100*r['ylast']:6.2f}% {r['plast']/r['p0']:15.3f}  "
          f"{fmt(r.get('m0_7'))} {fmt(r.get('m0_14'))} {fmt(r.get('m0_30'))} {fmt(r.get('m0_now'))} | {fmt(r.get('m1_now'))} | {fmt(r.get('m3_now'))}")
for key in ("m0_7", "m0_14", "m0_30", "m1_7", "m3_7", "m1_14", "m3_14"):
    vals = [r[key][0] for r in rows if key in r]
    if vals:
        win = sum(1 for x in vals if x > 1)
        print(f"{key}: n={len(vals)} median {st.median(vals):.2f}x  mean {st.mean(vals):.2f}x  >1x: {win}/{len(vals)}  min {min(vals):.2f} max {max(vals):.2f}")
json.dump(rows, open("bt_rows.json", "w"))
