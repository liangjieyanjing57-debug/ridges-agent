"""Public chain data only (no keys): entry payments per day, i.e. alpha burns on a few subnets and small TAO
transfers grouped by receiver. Usage: cand9.py blocks PART PARTS"""
import asyncio, hashlib, json, os, sys, time, collections

MODE, PART, PARTS = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
NETS = [int(x) for x in os.environ.get("NETS", "0").split(",")]
DAYS = float(os.environ.get("DAYS", "42")); STEP = float(os.environ.get("STEP", "0.5"))
SCAN_DAYS = float(os.environ.get("SCAN_DAYS", "3.2"))
BURN_NETS = {int(x) for x in os.environ.get("BURN_NETS", "133,99,121,15,91").split(",")}
PER_DAY = 7200
os.makedirs("stats", exist_ok=True)

A = b"123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
def ss58(pk):
    d = bytes([42]) + pk
    d += hashlib.blake2b(b"SS58PRE" + d, digest_size=64).digest()[:2]
    n = int.from_bytes(d, "big"); s = b""
    while n: n, r = divmod(n, 58); s = A[r:r+1] + s
    return s.decode()

def f(x):
    try: return float(getattr(x, "tao", x) or 0)
    except Exception:
        try: return float(str(x))
        except Exception: return 0.0

async def blocks():
    import websockets
    urls = ["wss://archive.chain.opentensor.ai:443", "wss://entrypoint-finney.opentensor.ai:443"]
    url = urls[PART % 2]
    burns, trans = [], []
    async def conn():
        return await websockets.connect(url, max_size=2**26, open_timeout=60, ping_interval=30)
    ws = await conn(); rid = 0
    async def rpc(ws, reqs):
        nonlocal rid
        ids = {}
        for m, p in reqs:
            rid += 1; ids[rid] = len(ids)
            await ws.send(json.dumps({"jsonrpc": "2.0", "id": rid, "method": m, "params": p}))
        res = [None] * len(reqs)
        while ids:
            d = json.loads(await asyncio.wait_for(ws.recv(), 60))
            if d.get("id") in ids:
                k = ids.pop(d["id"])
                if "error" in d: raise RuntimeError(str(d["error"])[:200])
                res[k] = d["result"]
        return res
    head = int((await rpc(ws, [("chain_getHeader", [])]))[0]["number"], 16)
    lo = int(head - SCAN_DAYS * PER_DAY); nums = list(range(lo, head))[PART::PARTS]
    t0 = time.time(); i = 0; bad = 0; B = 12; done = 0
    pat5 = bytes.fromhex("02c2eb0b")
    while i < len(nums):
        ch = nums[i:i + B]
        try:
            hs = await rpc(ws, [("chain_getBlockHash", [n]) for n in ch])
            bl = await rpc(ws, [("chain_getBlock", [h]) for h in hs])
        except Exception as e:
            bad += 1; print("err", repr(e)[:160], flush=True)
            if bad > 60: break
            await asyncio.sleep(min(60, 5 * bad))
            try: await ws.close()
            except Exception: pass
            url = urls[(urls.index(url) + 1) % 2]; ws = await conn(); continue
        for n, b in zip(ch, bl):
            for x in b["block"]["extrinsics"]:
                raw = bytes.fromhex(x[2:])
                k = 1 if raw[0] & 3 == 0 else 2 if raw[0] & 3 == 1 else 4
                signer = ss58(raw[k + 2:k + 34]) if len(raw) > k + 34 and raw[k] == 0x84 and raw[k + 1] == 0 else "?"
                p = raw.find(b"\x07")
                while p != -1 and p + 44 <= len(raw):
                    if raw[p + 1] in (100, 101, 102, 103) :
                        net = int.from_bytes(raw[p + 42:p + 44], "little"); amt = int.from_bytes(raw[p + 34:p + 42], "little")
                        if net in BURN_NETS and 10**6 <= amt <= 10**15 and signer != "?":
                            burns.append([n, net, raw[p + 1], signer[:10], round(amt / 1e9, 4)])
                    p = raw.find(b"\x07", p + 1)
                p = raw.find(b"\x05")
                while p != -1 and p + 39 <= len(raw):
                    if raw[p + 1] in (0, 3, 7) and raw[p + 2] == 0 and signer != "?":
                        c = int.from_bytes(raw[p + 35:p + 39], "little")
                        if c & 3 == 2 and 40_000_000 <= (c >> 2) <= 350_000_000:
                            trans.append([n, signer[:10], ss58(raw[p + 3:p + 35]), round((c >> 2) / 1e9, 5)])
                    p = raw.find(b"\x05", p + 1)
        done += len(ch); i += B
        if (i // B) % 100 == 0: print(f"{done}/{len(nums)} {time.time()-t0:.0f}s burns={len(burns)} t={len(trans)}", flush=True)
        if time.time() - t0 > 45 * 60: print("time budget"); break
    json.dump({"head": head, "lo": lo, "done": done, "of": len(nums), "burns": burns, "trans": trans}, open(f"stats/cand9_blocks_{PART}.json", "w"))
    print("burns", collections.Counter((b[1], b[2]) for b in burns)); print("dest", collections.Counter(t[2] for t in trans).most_common(8))

asyncio.run(blocks())
