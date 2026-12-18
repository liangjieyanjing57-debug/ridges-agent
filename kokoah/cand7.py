"""SN11: dump the latest public tempo statements' structure and anything about our hotkey / machine."""
import json, urllib.request
API = "https://provider.trajrl.com/api/subnet/v1/tempo/"
ME, MID = "5GguVFuW4rzGEEyzpGELE6MTu1TcJgZDV7RWE4b4iJHz64Em", "m_46a59872b9053225"
def get(p):
    req = urllib.request.Request(API + p, headers={"Accept": "application/json", "User-Agent": "sn11-public-statement-reader"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(json.loads(r.read().decode())["result_json"])
for p in ("latest", "26999", "26990"):
    try:
        res = get(p)
    except Exception as e:
        print("STM", p, "ERR", e); continue
    print("STM", p, "tempo", res.get("tempo"), "keys", list(res.keys()))
    s = json.dumps(res)
    for k in (ME, ME[:10], MID):
        i = s.find(k)
        print("STM", p, "find", k[:12], i, s[max(0, i - 300): i + 600] if i >= 0 else "")
    accs = res.get("accounts", [])
    if accs:
        print("STM", p, "account0", json.dumps(accs[0])[:900])
    for k, v in res.items():
        if k not in ("accounts",):
            print("STM", p, "field", k, json.dumps(v)[:500])
