"""Public chain data only (no keys): who paid one fixed small entry fee, per account and day. Usage: c2.py DAYS AMOUNT_RAO CONNS"""
import asyncio, hashlib, json, os, sys, time, collections, subprocess
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "websockets"], check=False)
import websockets
DAYS, AMT, CONNS = float(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]); os.makedirs("out", exist_ok=True)
P1 = AMT.to_bytes(8, "little"); P2 = ((AMT << 2) | 2).to_bytes(4, "little")
A = b"123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
def ss58(pk):
    d = bytes([42]) + pk; d += hashlib.blake2b(b"SS58PRE" + d, digest_size=64).digest()[:2]
    n = int.from_bytes(d, "big"); s = b""
    while n: n, r = divmod(n, 58); s = A[r:r+1] + s
    return s.decode()
U = ["wss://entrypoint-finney.opentensor.ai:443", "wss://archive.chain.opentensor.ai:443"]; HIT = []; DONE = [0]; HEAD = [0]
async def work(k, q):
    ws = None; rid = 0; bad = 0
    while True:
        try: ch = q.pop()
        except IndexError: return
        for t in range(8):
            try:
                if ws is None: ws = await websockets.connect(U[(k + t) % 2], max_size=2**26, open_timeout=60, ping_interval=30)
                async def rpc(reqs):
                    nonlocal rid
                    ids = {}
                    for m, p in reqs: rid += 1; ids[rid] = len(ids); await ws.send(json.dumps({"jsonrpc": "2.0", "id": rid, "method": m, "params": p}))
                    res = [None] * len(reqs)
                    while ids:
                        d = json.loads(await asyncio.wait_for(ws.recv(), 60))
                        if d.get("id") in ids:
                            if "error" in d: raise RuntimeError(str(d["error"])[:100])
                            res[ids.pop(d["id"])] = d["result"]
                    return res
                hs = await rpc([("chain_getBlockHash", [n]) for n in ch]); bl = await rpc([("chain_getBlock", [h]) for h in hs])
                for n, b in zip(ch, bl):
                    for x in b["block"]["extrinsics"]:
                        raw = bytes.fromhex(x[2:])
                        if P1 in raw or P2 in raw:
                            i = 1 if raw[0] & 3 == 0 else 2 if raw[0] & 3 == 1 else 4
                            s = ss58(raw[i + 2:i + 34]) if len(raw) > i + 34 and raw[i] == 0x84 and raw[i + 1] == 0 else "?"
                            j = raw.find(P1) if P1 in raw else raw.find(P2); HIT.append((n, s, raw[-90:-60].hex() if len(raw) > 90 else raw.hex(), len(raw), raw[max(0, j - 40):j + 12].hex()))
                DONE[0] += len(ch); break
            except Exception as e:
                bad += 1
                try: await ws.close()
                except Exception: pass
                ws = None; await asyncio.sleep(min(20, 2 * (t + 1)))
async def main():
    ws = await websockets.connect(U[0], max_size=2**26, open_timeout=60); await ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "chain_getHeader", "params": []})); HEAD[0] = int(json.loads(await ws.recv())["result"]["number"], 16); await ws.close()
    lo = int(HEAD[0] - DAYS * 7200); N = list(range(lo, HEAD[0])); q = [N[i:i + 12] for i in range(0, len(N), 12)]
    async def rep():
        t0 = time.time()
        while q: await asyncio.sleep(60); print("%.0fs %d/%d hits %d" % (time.time() - t0, DONE[0], len(N), len(HIT)), flush=True)
    r = asyncio.create_task(rep()); await asyncio.gather(*[work(k, q) for k in range(CONNS)]); r.cancel()
    json.dump(dict(head=HEAD[0], lo=lo, done=DONE[0], of=len(N), hit=HIT), open("out/c2.json", "w"))
    c = collections.Counter(h[1] for h in HIT); print("blocks", DONE[0], "of", len(N), "hits", len(HIT), "accounts", len(c)); print(c.most_common(60)); print("shapes", collections.Counter(h[3] for h in HIT).most_common(8)); print("near", collections.Counter(h[4][:24] for h in HIT).most_common(8))
asyncio.run(main())
