"""Public scoring record of every linked address of one subnet (documented public JSON) - daily returns only."""
import json, urllib.request, time, os
os.makedirs("out", exist_ok=True); B = "https://api.kokoah.com/subnet/"
def g(u, n=4):
    for k in range(n):
        try: return json.loads(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=40).read())
        except Exception as e: err = repr(e)[:140]; time.sleep(2 * (k + 1))
    print("ERR", u, err); return None
L = g(B + "leaderboard"); D = {}
rows = L if isinstance(L, list) else (L or {}).get("miners") or (L or {}).get("leaderboard") or (L or {}).get("rows") or []
print("rows", len(rows), [k for k in L][:12] if isinstance(L, dict) else "")
json.dump(L, open("out/lb.json", "w"))
for r in rows:
    a = r["address"]; D[a] = g(B + "accounts/" + a); time.sleep(0.4)
json.dump(D, open("out/k4.json", "w")); x = next((v for v in D.values() if v), None); print(json.dumps(x)[:1500])
