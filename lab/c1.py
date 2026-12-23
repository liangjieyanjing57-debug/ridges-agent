"""Public chain data only (no keys): published lines and paid uids of a few subnets (raw storage reads)."""
import asyncio, hashlib, json, os, re, struct, subprocess, sys, time, collections, urllib.request
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "websockets", "xxhash"], check=False)
import websockets, xxhash
NETS = [int(x) for x in sys.argv[1].split(",")]; SHOW = int(sys.argv[2]); os.makedirs("out", exist_ok=True)
A = b"123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
def ss58(pk):
    d = bytes([42]) + pk; d += hashlib.blake2b(b"SS58PRE" + d, digest_size=64).digest()[:2]
    n = int.from_bytes(d, "big"); s = b""
    while n: n, r = divmod(n, 58); s = A[r:r+1] + s
    return s.decode()
def tw(s): return struct.pack("<QQ", xxhash.xxh64(s.encode(), seed=0).intdigest(), xxhash.xxh64(s.encode(), seed=1).intdigest())
def pre(m, f, n=None): return tw(m) + tw(f) + (struct.pack("<H", n) if n is not None else b"")
async def main():
    for url in ("wss://entrypoint-finney.opentensor.ai:443", "wss://archive.chain.opentensor.ai:443"):
        try: ws = await websockets.connect(url, max_size=2**27, open_timeout=60, ping_interval=30); break
        except Exception as e: print("conn", url, repr(e)[:120], flush=True)
    rid = 0
    async def rpc(m, p):
        nonlocal rid
        rid += 1; await ws.send(json.dumps({"jsonrpc": "2.0", "id": rid, "method": m, "params": p}))
        while True:
            d = json.loads(await asyncio.wait_for(ws.recv(), 90))
            if d.get("id") == rid:
                if "error" in d: raise RuntimeError(str(d["error"])[:200])
                return d["result"]
    async def keys(p):
        o = []; last = None
        while True:
            r = await rpc("state_getKeysPaged", ["0x" + p.hex(), 500, last] if last else ["0x" + p.hex(), 500])
            o += r
            if len(r) < 500: return o
            last = r[-1]
    async def vals(ks, bh):
        o = {}
        for i in range(0, len(ks), 400):
            r = await rpc("state_queryStorageAt", [ks[i:i+400], bh])
            for x in r:
                for k, v in x["changes"]: o[k] = bytes.fromhex(v[2:]) if v else None
        return o
    bh = await rpc("chain_getBlockHash", []); head = int((await rpc("chain_getHeader", [bh]))["number"], 16); OUT = dict(head=head, t=time.time())
    print("head", head, time.strftime("%FT%TZ", time.gmtime()), flush=True)
    for n in NETS:
        P = {f: pre("SubtensorModule", f, n) for f in ("Keys", "BlockAtRegistration", "Incentive", "SubnetOwnerHotkey", "SubnetOwner")}
        K = await vals(await keys(P["Keys"]), bh); R = await vals(await keys(P["BlockAtRegistration"]), bh)
        uid = {ss58(v): struct.unpack("<H", bytes.fromhex(k[2:])[-2:])[0] for k, v in K.items() if v}; inv = {b: a for a, b in uid.items()}
        reg = {struct.unpack("<H", bytes.fromhex(k[2:])[-2:])[0]: int.from_bytes(v, "little") for k, v in R.items() if v}
        one = await vals(["0x" + P[f].hex() for f in ("Incentive", "SubnetOwnerHotkey", "SubnetOwner")], bh)
        iv = one["0x" + P["Incentive"].hex()] or b""
        if not iv:   # keyed by mechanism index in newer runtimes
            pass
        off = 1 if iv and iv[0] & 3 == 0 else 2 if iv and iv[0] & 3 == 1 else 4; inc = [x[0] for x in struct.iter_unpack("<H", iv[off:off + 2 * ((len(iv) - off) // 2)])]
        ohk = one["0x" + P["SubnetOwnerHotkey"].hex()]; ock = one["0x" + P["SubnetOwner"].hex()]; ohk = ss58(ohk) if ohk else None; ock = ss58(ock) if ock else None
        tot = sum(inc) or 1; pay = sorted(((x, i) for i, x in enumerate(inc) if x), reverse=True)[:14]
        cp = pre("Commitments", "CommitmentOf", n); C = []
        V = await vals(await keys(cp), bh)
        for k, v in V.items():
            if not v: continue
            hk = ss58(bytes.fromhex(k[2:])[-32:]); C.append(dict(hk=hk, uid=uid.get(hk), block=int.from_bytes(v[8:12], "little"), txt=" ".join(x.decode() for x in re.findall(rb"[\x20-\x7e]{4,}", v[12:]))))
        ok = {}
        for hk in {c["hk"] for c in C} | {inv[i] for _, i in pay if i in inv}:
            pass
        want = list({c["hk"] for c in C} | {inv[i] for _, i in pay if i in inv})
        def dec58(s):
            n_ = 0
            for ch in s.encode(): n_ = n_ * 58 + A.index(ch)
            return n_.to_bytes(35, "big")[1:33]
        ko = {("0x" + (pre("SubtensorModule", "Owner") + hashlib.blake2b(dec58(h), digest_size=16).digest() + dec58(h)).hex()): h for h in want}
        VO = await vals(list(ko), bh); ok = {ko[k]: (ss58(v) if v else None) for k, v in VO.items() if k in ko}
        for c in C: c["cold"] = ok.get(c["hk"])
        C.sort(key=lambda c: c["block"])
        print("== net", n, "N", len(uid), "owner cold", str(ock)[:8], "owner hot", str(ohk)[:8], "uid", uid.get(ohk))
        print("paid", [(i, round(x / tot, 3), str(inv.get(i))[:8], str(ok.get(inv.get(i)))[:8], "reg %.1fd" % ((head - reg.get(i, head)) / 7200)) for x, i in pay])
        cnt = collections.Counter(int((head - c["block"]) / 7200) for c in C); print("published lines", len(C), "of registered uids", sum(c["uid"] is not None for c in C), "by age in days", sorted(cnt.items())[:40])
        for c in C[-SHOW:]: print("  %6.2fd uid %s %s cold %s | %s" % ((head - c["block"]) / 7200, c["uid"], c["hk"][:8], str(c["cold"])[:8], c["txt"][:170]))
        rg = sorted((head - b) / 7200 for b in reg.values()); print("registered within 1/3/7/14/30 days:", [sum(a <= x for a in rg) for x in (1, 3, 7, 14, 30)], "oldest %.0f" % rg[-1], flush=True)
        OUT[str(n)] = dict(C=C, inc=inc, keys=inv, reg=reg, owner=ock, ohk=ohk)
    json.dump(OUT, open("out/c1.json", "w"))
asyncio.run(main())
for u in ("https://swarm124.com/robots.txt", "https://elobrowser.com/robots.txt"):
    try: print("ROBOTS", u, urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=30).read().decode()[:600].replace("\n", " | "))
    except Exception as e: print("ROBOTS", u, repr(e)[:150])
