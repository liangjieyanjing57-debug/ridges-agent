"""Which long price histories can a runner fetch? (HEAD / small GETs only)"""
import json, time, urllib.request, urllib.error, datetime as dt
def head(u):
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, method="HEAD", headers={"User-Agent": "Mozilla/5.0"}), timeout=30)
        return f"{r.status} {int(r.headers.get('Content-Length') or 0)//1024}KB"
    except urllib.error.HTTPError as e: return f"HTTP {e.code}"
    except Exception as e: return repr(e)[:80]
V = "https://data.binance.vision/data"
for a in ("BTC", "ETH", "SOL", "XRP", "HYPE"):
    for m in ("2023-01", "2024-01", "2025-07", "2026-11"):
        print(a, m, "spot", head(f"{V}/spot/monthly/klines/{a}USDT/1m/{a}USDT-1m-{m}.zip"), "| um", head(f"{V}/futures/um/monthly/klines/{a}USDT/1m/{a}USDT-1m-{m}.zip"))
    print(a, "daily 2026-12-20 spot", head(f"{V}/spot/daily/klines/{a}USDT/1m/{a}USDT-1m-2026-12-20.zip"), "| um", head(f"{V}/futures/um/daily/klines/{a}USDT/1m/{a}USDT-1m-2026-12-20.zip"))
def post(body):
    for i in range(4):
        try:
            return json.loads(urllib.request.urlopen(urllib.request.Request("https://api.hyperliquid.xyz/info", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}), timeout=60).read())
        except Exception as e: err = e; time.sleep(5)
    return repr(err)
now = int(time.time() * 1000)
f = lambda t: dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc).strftime("%Y-%m-%d %H:%M")
for coin in ("@107", "HYPE", "xyz:GOLD", "xyz:NVDA", "xyz:TSLA", "xyz:AAPL", "xyz:GOOGL", "xyz:SP500", "xyz:SPCX", "xyz:CL"):
    out = []
    for iv, ms in (("1m", 60000), ("5m", 300000), ("15m", 900000), ("1h", 3600000), ("1d", 86400000)):
        r = post({"type": "candleSnapshot", "req": {"coin": coin, "interval": iv, "startTime": now - 5200 * ms, "endTime": now}})
        out.append(f"{iv}: {len(r)} from {f(r[0]['t'])}" if isinstance(r, list) and r else f"{iv}: {str(r)[:60]}"); time.sleep(1.2)
    print(coin, " | ".join(out))
for s in ("NVDA", "ES=F", "GC=F", "CL=F"):
    for iv, rg in (("1m", "7d"), ("5m", "60d"), ("1h", "730d")):
        try:
            u = f"https://query1.finance.yahoo.com/v8/finance/chart/{s}?interval={iv}&range={rg}&includePrePost=true"
            j = json.loads(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=30).read())
            t = j["chart"]["result"][0]["timestamp"]; print("yahoo", s, iv, len(t), f(t[0] * 1000), "->", f(t[-1] * 1000))
        except Exception as e: print("yahoo", s, iv, repr(e)[:90])
        time.sleep(1)
for u in ("https://www.deribit.com/api/v2/public/get_volatility_index_data?currency=BTC&start_timestamp=1700000000000&end_timestamp=1700360000000&resolution=3600",):
    try: j = json.loads(urllib.request.urlopen(u, timeout=30).read()); print("deribit dvol", len(j["result"]["data"]))
    except Exception as e: print("deribit", repr(e)[:90])
print("done")
