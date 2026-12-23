"""Log of one public exchange's market data: best bid/ask, reference and mark price, trades of small markets.
No keys, no account, no orders. Usage: m1.py MINUTES STEP_SECONDS"""
import asyncio, json, os, sys, time, urllib.request, numpy as np
MIN, STEP = float(sys.argv[1]), float(sys.argv[2]); os.makedirs("pub", exist_ok=True)
def info(b, n=6):
    for k in range(n):
        try: return json.loads(urllib.request.urlopen(urllib.request.Request("https://api.hyperliquid.xyz/info", data=json.dumps(b).encode(), headers={"Content-Type": "application/json"}), timeout=40).read())
        except Exception as e: err = repr(e)[:120]; time.sleep(2 * (k + 1))
    print("ERR", b, err, flush=True); return None
M = []
for d in ("", "xyz", "io", "para", "mkts", "flx", "vntl", "hyna", "km", "cash", "abcd"):
    m = info({"type": "metaAndAssetCtxs", "dex": d}); time.sleep(0.3)
    if not m: continue
    for u, c in zip(m[0]["universe"], m[1]):
        if u.get("isDelisted"): continue
        M.append(dict(coin=u["name"], dex=d or "main", vol=float(c.get("dayNtlVlm") or 0), szd=u.get("szDecimals"), lev=u.get("maxLeverage"), growth=u.get("growthMode"), fund=c.get("funding")))
M = [m for m in M if m["dex"] != "main" or m["vol"] < 3e7]; IX = {m["coin"]: i for i, m in enumerate(M)}; print("markets", len(M), flush=True)
json.dump(M, open("pub/markets.json", "w"))
SUB = [{"type": "bbo", "coin": m["coin"]} for m in M] + [{"type": "activeAssetCtx", "coin": m["coin"]} for m in M]
SUB += [{"type": "trades", "coin": m["coin"]} for m in sorted(M, key=lambda m: m["vol"]) if m["dex"] != "main"][:max(0, 990 - len(SUB))]
print("subscriptions", len(SUB), flush=True)
Q, C, T = [], [], []; LQ, LC, SQ, SC = {}, {}, {}, {}; part = 0
BK = np.array([20, 50, 100, 300, 1000.0])
def flush():
    global Q, C, T, part
    if not Q: return
    q = np.array(Q, float); c = np.array(C, float) if C else np.zeros((0, 5)); t = np.array(T, float) if T else np.zeros((0, 5)); Q, C, T = [], [], []
    f = "pub/p%03d.npz" % part
    np.savez_compressed(f, qt=q[:, 0].astype(np.int32), qi=q[:, 1].astype(np.int16), qb=q[:, 2].astype(np.float32), qa=q[:, 3].astype(np.float32), qs=q[:, 4:6].astype(np.uint8),
                        ct=c[:, 0].astype(np.int32), ci=c[:, 1].astype(np.int16), co=c[:, 2].astype(np.float32), cm=c[:, 3].astype(np.float32), cf=c[:, 4].astype(np.float32),
                        tt=t[:, 0].astype(np.int32), ti=t[:, 1].astype(np.int16), tp=t[:, 2].astype(np.float32), tz=(t[:, 3] * t[:, 4]).astype(np.float32))
    print(time.strftime("%H:%M:%S"), "part", part, len(q), len(c), len(t), os.path.getsize(f), flush=True); part += 1
def on(m):
    ch, d = m.get("channel"), m.get("data")
    if ch == "bbo" and d["coin"] in IX:
        b, a = d["bbo"]
        if b and a: LQ[IX[d["coin"]]] = (float(b["px"]), float(a["px"]), float(b["sz"]), float(a["sz"]))
    elif ch == "activeAssetCtx" and d["coin"] in IX:
        x = d["ctx"]; LC[IX[d["coin"]]] = (float(x.get("oraclePx") or 0), float(x.get("markPx") or 0), float(x.get("funding") or 0))
    elif ch == "trades":
        for x in d:
            if x["coin"] in IX: T.append((x["time"] // 1000, IX[x["coin"]], float(x["px"]), float(x["sz"]), 1 if x["side"] == "B" else -1))
async def feed(end):
    import websockets
    while time.time() < end:
        try:
            async with websockets.connect("wss://api.hyperliquid.xyz/ws", max_size=2**26, open_timeout=30, ping_interval=None) as ws:
                for i, s in enumerate(SUB):
                    await ws.send(json.dumps({"method": "subscribe", "subscription": s}))
                    if i % 20 == 19: await asyncio.sleep(0.25)
                last = time.time()
                while time.time() < end:
                    try: r = await asyncio.wait_for(ws.recv(), 20)
                    except asyncio.TimeoutError: await ws.send('{"method":"ping"}'); r = await asyncio.wait_for(ws.recv(), 20)
                    on(json.loads(r))
                    if time.time() - last > 40: await ws.send('{"method":"ping"}'); last = time.time()
        except Exception as e: print("ws", repr(e)[:150], flush=True); await asyncio.sleep(3)
async def tick(end):
    nxt = time.time() + 1800
    while time.time() < end:
        await asyncio.sleep(STEP - time.time() % STEP); t = int(time.time())
        for i, (b, a, x, y) in list(LQ.items()):
            v = (b, a, int(np.searchsorted(BK, x * b)), int(np.searchsorted(BK, y * a)))
            if SQ.get(i) != v: SQ[i] = v; Q.append((t, i) + v)
        for i, (o, m, f) in list(LC.items()):
            z = SC.get(i)
            if z is None or t - z[0] >= 600 or abs(o - z[1]) > 0.5e-4 * o or abs(m - z[2]) > 2e-4 * m: SC[i] = (t, o, m); C.append((t, i, o, m, f))
        if time.time() > nxt: flush(); nxt += 1800
async def main():
    end = time.time() + MIN * 60; await asyncio.gather(feed(end), tick(end)); flush()
asyncio.run(main())
