"""Public chain data only (no keys): (a) who held the paid seats of some subnets over the past weeks,
(b) how many entry payments were made per day (alpha burns on one subnet, small fixed TAO transfers).
Usage: cand8.py hist PART PARTS | cand8.py blocks PART PARTS"""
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

async def hist():
    import bittensor as bt
    out = open(f"stats/cand8_hist_{PART}.jsonl", "w"); t0 = time.time()
    pts = [i * STEP for i in range(int(DAYS / STEP) + 1)][PART::PARTS]
    async with bt.Client("finney") as c:
        head = await c.block()
        for t in pts:
            block = int(head - t * PER_DAY); snap = None
            for a in range(5):
                try:
                    snap = await c.at(block); prices = await asyncio.wait_for(snap.read("alpha_prices"), 120); break
                except Exception as e:
                    print("retry", t, repr(e)[:160], flush=True); snap = None; await asyncio.sleep(30 + 30 * a)
            if snap is None: continue
            try:
                p = await asyncio.wait_for(snap.read("tao_usd_price"), 60); usd = p.get("feed_usd") or p.get("accepted_usd")
            except Exception: usd = None
            sem = asyncio.Semaphore(6)
            nets = NETS if NETS != [0] else sorted(int(k) for k in prices.keys() if int(k) != 0)
            async def one(n):
                async with sem:
                    for a in range(3):
                        try:
                            mg = await asyncio.wait_for(snap.read("metagraph", netuid=n), 120); break
                        except Exception as e:
                            err = repr(e)[:120]; await asyncio.sleep(5 + 10 * a)
                    else: return {"t": t, "n": n, "err": err}
                if mg is None: return {"t": t, "n": n, "err": "none"}
                g = mg.get
                em = [f(x) / 1e9 for x in (g("emission") or [])]; inc = [f(x) for x in (g("incentives") or [])]
                reg = [int(f(x)) for x in (g("block_at_registration") or [])]
                cks = [str(x) for x in (g("coldkeys") or [])]; hks = [str(x) for x in (g("hotkeys") or [])]
                own = str(g("owner_hotkey") or ""); tempo = int(f(g("tempo") or 360)) or 360
                k = PER_DAY / (tempo + 1) * f(prices.get(n))
                by = {}
                for i in range(len(em)):
                    if i < len(inc) and inc[i] > 0 and em[i] > 0:
                        nm = "OWNER" if hks[i] == own else cks[i][:8]
                        d = by.setdefault(nm, [0.0, 0, 9e9]); d[0] += em[i] * k; d[1] += 1
                        d[2] = min(d[2], (block - reg[i]) / PER_DAY if len(reg) == len(em) else 9e9)
                top = sorted(by.items(), key=lambda kv: -kv[1][0])[:14]
                young = sum(1 for r in reg if block - r < PER_DAY)
                return {"t": t, "b": block, "n": n, "px": f(prices.get(n)), "usd": usd, "uids": len(em), "reg1d": young,
                        "burn": f(g("burn")), "top": [[a, round(d[0], 4), d[1], round(d[2], 2)] for a, d in top]}
            for r in await asyncio.gather(*[one(n) for n in nets]): out.write(json.dumps(r) + "\n")
            out.flush(); print(f"t={t} block={block} {time.time()-t0:.0f}s", flush=True)
            if time.time() - t0 > 45 * 60: print("time budget"); break
    out.close()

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
                p = raw.find(pat5)
                while p != -1:
                    if p >= 35 and raw[p - 33] == 0 and raw[p - 35] == 5 and raw[p - 34] in (0, 3, 7) and signer != "?":
                        trans.append([n, signer[:10], ss58(raw[p - 32:p])])
                    p = raw.find(pat5, p + 1)
        done += len(ch); i += B
        if (i // B) % 100 == 0: print(f"{done}/{len(nums)} {time.time()-t0:.0f}s burns={len(burns)} t={len(trans)}", flush=True)
        if time.time() - t0 > 45 * 60: print("time budget"); break
    json.dump({"head": head, "lo": lo, "done": done, "of": len(nums), "burns": burns, "trans": trans}, open(f"stats/cand8_blocks_{PART}.json", "w"))
    print("burns", collections.Counter((b[1], b[2]) for b in burns)); print("dest", collections.Counter(t[2] for t in trans).most_common(8))

asyncio.run(hist() if MODE == "hist" else blocks())
