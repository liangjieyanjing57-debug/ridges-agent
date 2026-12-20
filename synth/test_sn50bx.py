import json, runpy, os
runpy.run_path("kokoah/sn50_bx.py")
d = json.load(open("stats/sn50_bx.json"))
print("PL", json.dumps(d.get("pot_leaders"), default=str))
print("OV", json.dumps(d.get("overall_top3_contribution"), default=str))
print("ERR", {k: v for k, v in d.items() if k.endswith("_err")})
