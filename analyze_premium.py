import json, sys
d = json.load(open(sys.argv[1]))
DEP = 8334450
print("head", d.get("head"), "fatal" if d.get("fatal") else "")
if d.get("fatal"): print(d["fatal"][-800:])
print("limit history (days ago: limit / total networks):")
for k, v in sorted(d.get("limits", {}).items(), key=lambda kv: -float(kv[0])):
    print(f"  {float(k):>4.0f}d: {v}")
for n, ser in d.get("series", {}).items():
    rows = []
    for day, s in sorted(ser.items(), key=lambda kv: -float(kv[0])):
        if not isinstance(s, dict) or "tao_in" not in s or not s.get("alpha_in"):
            rows.append(f"{float(day):>3.0f}d: {s}")
            continue
        T, A, S, Pr = s["tao_in"], s["alpha_in"], s["staked"], s["protocol_alpha"] or 0
        legacy = (s["registered_at"] or 0) <= DEP
        L = T / (Pr + S + (0 if legacy else A))
        p = T / A
        rows.append(f"{float(day):>3.0f}d: spot {p:.6f} liq {L:.6f} ratio {L/p:5.2f}  mp {s['moving_price']:.6f}  T {T/1e9:8.1f}  A {A/1e15:6.3f}M  S {S/1e15:6.3f}M  Pr {Pr/1e15:5.3f}M")
    reg = next((s.get("registered_at") for s in ser.values() if isinstance(s, dict) and s.get("registered_at")), None)
    print(f"\nSN{n} reg {reg} {'legacy' if reg and reg <= DEP else 'new-rule'}")
    for r in rows: print("  ", r)
