"""Public boards of one subnet's competitions (documented GET endpoints for any participant): who leads, score to beat."""
import json, urllib.request, time, os, re, urllib.robotparser
os.makedirs("out", exist_ok=True)
D = [("coldplate-1-2","ai-coldplate-nextstate-twin"),("sic-1-0","sic-power-inverter-electrothermal-busbar"),("rb-2-3","f08-ribbed-bracket"),("motor-1-13","electric-motor-magnetics"),("cowos-1-1","cowos-pinfin-jet-coldplate"),("warpage-1-1","package-warpage-tim-mechanics"),("flexspline-1-0","strainwave-flexspline-mechanics"),("endwinding-1-0","qdd-3d-endwinding-and-ac-slot-eddy"),("qdd-policy-1-1","qdd-active-notch-thermal-simplex-policy"),("boiling-1-0","two-phase-microchannel-boiling-coldplate"),("manifold-1-2","rack-cdu-manifold-uqd-maldistribution"),("bearing-1-2","cross-roller-bearing-tilt-contact")]
def g(u):
    for k in range(3):
        try: return urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "curl/8.5.0"}), timeout=30).read().decode("utf-8", "replace")
        except Exception as e: err = repr(e)[:160]; time.sleep(2)
    return "ERR " + err
O = {}
for d, c in D:
    b = "https://%s.carbonphysics.ai" % d; k = g(b + "/carbon/v1/koth/%s/v3" % c); i = g(b + "/carbon/v1/construction/intake"); O[c] = dict(koth=k, intake=i)
    print("==", d, k[:900].replace("\n", " ")); print("   intake", i[:300].replace("\n", " "), flush=True); time.sleep(0.5)
r = g("https://dashboard.carbonphysics.ai/robots.txt"); print("ROBOTS", r[:300])
json.dump(O, open("out/b1.json", "w"))
