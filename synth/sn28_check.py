"""SN28 gm (SayGM): per-UID emission ($/day) with full hotkeys, plus registry public earnings and products."""
import asyncio, json, subprocess, sys, time, urllib.request
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "bittensor==11.3.8"], check=True)
import bittensor as bt
REG = "https://registry.saygm.com"
def get(url):
    err = None
    for i in range(3):
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "sn28-check"}), timeout=30)
            b = r.read()
            try: return json.loads(b)
            except Exception: return {"_text": b[:2000].decode("utf-8", "replace")}
        except Exception as e:
            err = e; time.sleep(2)
    return {"error": str(err), "url": url}
def f(x):
    try: return float(x)
    except Exception: return float(str(x).split()[0]) if x else 0.0
async def main():
    cg = get("https://api.coingecko.com/api/v3/simple/price?ids=bittensor&vs_currencies=usd")
    usd = float(cg.get("bittensor", {}).get("usd") or 170)
    async with bt.Client("finney") as c:
        block = await c.block()
        prices = await c.read("alpha_prices")
        px = f(prices.get(28))
        mg = await c.read("metagraph", netuid=28)
    g = mg.get
    em = [f(x) / 1e9 for x in (g("emission") or [])]
    hks = [str(h) for h in (g("hotkeys") or [])]
    cks = [str(h) for h in (g("coldkeys") or [])]
    reg = [int(f(x)) for x in (g("block_at_registration") or [])]
    tempo = int(f(g("tempo") or 360)) or 360
    per_day = 7200 / (tempo + 1)
    rows = sorted([(em[i] * per_day * px * usd, i, hks[i], cks[i] if i < len(cks) else "", (block - reg[i]) / 7200 if i < len(reg) else None) for i in range(len(em))], reverse=True)
    print("@@meta@@" + json.dumps({"block": block, "alpha_tao": px, "tao_usd": usd, "n": len(em), "owner": str(g("owner_hotkey") or "")}))
    print("@@uids@@" + json.dumps([{"usd_day": round(u, 2), "uid": i, "hotkey": h, "coldkey": ck, "age_d": round(a, 1) if a is not None else None} for u, i, h, ck, a in rows[:60]]))
    for p in ["/products", "/miners", "/stats", "/epochs", "/leaderboard", "/health"]:
        print(f"@@reg{p}@@" + json.dumps(get(REG + p), ensure_ascii=False)[:30000])
    for u, i, h, ck, a in rows[:30]:
        print(f"@@earn/{i}@@" + json.dumps(get(f"{REG}/miners/{h}/earnings"), ensure_ascii=False)[:4000])
        time.sleep(0.3)
    print("@@done@@")
asyncio.run(main())
