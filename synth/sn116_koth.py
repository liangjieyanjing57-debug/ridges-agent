"""SN116 Carbon: live KOTH state per door (to_beat, king, history), intake, and dashboard feeds."""
import json, time, urllib.request
doors = [("coldplate-1-2","ai-coldplate-nextstate-twin"),("sic-1-0","sic-power-inverter-electrothermal-busbar"),
         ("rb-2-3","f08-ribbed-bracket"),("motor-1-13","electric-motor-magnetics"),("cowos-1-1","cowos-pinfin-jet-coldplate"),
         ("warpage-1-1","package-warpage-tim-mechanics"),("flexspline-1-0","strainwave-flexspline-mechanics"),
         ("endwinding-1-0","qdd-3d-endwinding-and-ac-slot-eddy"),("qdd-policy-1-1","qdd-active-notch-thermal-simplex-policy"),
         ("boiling-1-0","two-phase-microchannel-boiling-coldplate"),("manifold-1-2","rack-cdu-manifold-uqd-maldistribution"),
         ("bearing-1-2","cross-roller-bearing-tilt-contact")]
def get(url):
    err = None
    for i in range(3):
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "sn116-check"}), timeout=30)
            b = r.read()
            try: return json.loads(b)
            except Exception: return {"_text": b[:3000].decode("utf-8", "replace")}
        except Exception as e:
            err = e; time.sleep(3)
    return {"error": str(err), "url": url}
for host, ch in doors:
    base = f"https://{host}.carbonphysics.ai"
    print(f"@@koth/{ch}@@" + json.dumps(get(f"{base}/carbon/v1/koth/{ch}/v3"), ensure_ascii=False))
    print(f"@@intake/{ch}@@" + json.dumps(get(f"{base}/carbon/v1/construction/intake"), ensure_ascii=False))
for p in ["https://dashboard.carbonphysics.ai/api/leaderboard", "https://dashboard.carbonphysics.ai/api/kings",
          "https://dashboard.carbonphysics.ai/api/emissions", "https://dashboard.carbonphysics.ai/"]:
    print(f"@@{p}@@" + json.dumps(get(p), ensure_ascii=False)[:20000])
print("@@done@@")
