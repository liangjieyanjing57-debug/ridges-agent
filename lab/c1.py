"""Public chain data only (no keys): published lines (commitments) and paid uids of a few subnets, and two public web pages' robots."""
import json, os, sys, time, collections, subprocess, urllib.request
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "async-substrate-interface"], check=False)
from async_substrate_interface.sync_substrate import SubstrateInterface
os.makedirs("out", exist_ok=True); NETS = [int(x) for x in sys.argv[1].split(",")]; OUT = {}
s = None
for u in ("wss://entrypoint-finney.opentensor.ai:443", "wss://archive.chain.opentensor.ai:443"):
    try: s = SubstrateInterface(url=u, ss58_format=42); break
    except Exception as e: print("conn", u, repr(e)[:120])
bh = s.get_chain_head(); head = s.get_block_number(bh); print("head", head, time.strftime("%FT%TZ", time.gmtime()), flush=True); OUT["head"] = head; OUT["t"] = time.time()
def val(x): return getattr(x, "value", x)
def q(m, f, p):
    for k in range(4):
        try: return val(s.query(m, f, p, block_hash=bh))
        except Exception as e: err = repr(e)[:160]; time.sleep(2)
    print("ERR", m, f, p, err); return None
def dec(fields):
    o = []
    def walk(z):
        if isinstance(z, dict):
            for k, v in z.items():
                if isinstance(v, str) and v.startswith("0x"):
                    try: o.append(bytes.fromhex(v[2:]).decode("utf-8", "replace"))
                    except Exception: o.append(v)
                elif isinstance(v, (bytes, bytearray)): o.append(bytes(v).decode("utf-8", "replace"))
                elif isinstance(v, str): o.append(v)
                elif isinstance(v, (list, tuple)) and v and all(isinstance(i, int) for i in v): o.append(bytes(v).decode("utf-8", "replace"))
                else: walk(v)
        elif isinstance(z, (list, tuple)):
            if z and all(isinstance(i, int) for i in z): o.append(bytes(z).decode("utf-8", "replace"))
            else:
                for v in z: walk(v)
    walk(fields); return " ".join(o)
for n in NETS:
    N = q("SubtensorModule", "SubnetworkN", [n]); inc = q("SubtensorModule", "Incentive", [n]) or []
    keys = {}
    for k, v in s.query_map("SubtensorModule", "Keys", [n], block_hash=bh, page_size=300): keys[int(val(k))] = val(v)
    uid = {v: k for k, v in keys.items()}
    reg = {}
    for k, v in s.query_map("SubtensorModule", "BlockAtRegistration", [n], block_hash=bh, page_size=300): reg[int(val(k))] = val(v)
    own = q("SubtensorModule", "SubnetOwner", [n]); ohk = q("SubtensorModule", "SubnetOwnerHotkey", [n])
    print("== net", n, "N", N, "owner cold", str(own)[:10], "owner hot", str(ohk)[:10], "uid", uid.get(ohk)); C = []
    try:
        for k, v in s.query_map("Commitments", "CommitmentOf", [n], block_hash=bh, page_size=300):
            hk = val(k); v = val(v); C.append(dict(hk=hk, block=v.get("block"), txt=dec((v.get("info") or {}).get("fields")), uid=uid.get(hk)))
    except Exception as e: print("commit err", repr(e)[:200])
    C.sort(key=lambda c: c["block"] or 0)
    for c in C: c["cold"] = q("SubtensorModule", "Owner", [c["hk"]]) if n in (113, 14, 70) or len(C) < 90 else None
    pay = sorted(((i, x) for i, x in enumerate(inc) if x), key=lambda z: -z[1])[:12]; tot = sum(x for x in inc) or 1
    print("paid", [(i, round(x / tot, 3), str(keys.get(i))[:8], "reg %.1fd" % ((head - reg.get(i, head)) / 7200)) for i, x in pay])
    print("commitments", len(C)); print("  by age days:", collections.Counter(int((head - c["block"]) / 7200) for c in C if c["block"]).most_common(40))
    for c in C[-int(sys.argv[2]):]: print("  %5.2fd uid %s %s cold %s | %s" % ((head - (c["block"] or 0)) / 7200, c["uid"], str(c["hk"])[:8], str(c["cold"])[:8], c["txt"][:150].replace("\n", " ")))
    rg = sorted(((head - b) / 7200, i) for i, b in reg.items()); print("registrations last 1/3/7/14 d:", [sum(a <= x for a, _ in rg) for x in (1, 3, 7, 14)], "oldest", "%.0f" % rg[-1][0], flush=True)
    OUT[str(n)] = dict(C=C, inc=inc, keys=keys, reg=reg, owner=own, ohk=ohk)
json.dump(OUT, open("out/c1.json", "w"), default=str)
for u in ("https://swarm124.com/robots.txt", "https://elobrowser.com/robots.txt", "https://cacheon.ai/robots.txt"):
    try: print("ROBOTS", u, urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=30).read().decode()[:600].replace("\n", " | "))
    except Exception as e: print("ROBOTS", u, repr(e)[:150])
