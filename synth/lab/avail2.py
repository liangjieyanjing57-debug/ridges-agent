"""24/7 one-minute history for stock / gold / oil perpetuals on public dumps?"""
import re, sys, json, urllib.request
sys.path.insert(0, "synth/lab")
import clib as L
def listing(prefix):
    out, marker = [], ""
    while True:
        u = f"https://s3-ap-northeast-1.amazonaws.com/data.binance.vision?delimiter=/&prefix={prefix}" + (f"&marker={marker}" if marker else "")
        x = L.fetch(u).decode(); p = re.findall(r"<Prefix>([^<]+)</Prefix>", x); out += [q for q in p if q != prefix]
        if "<IsTruncated>true" not in x: return out
        marker = re.findall(r"<NextMarker>([^<]+)</NextMarker>", x)[0]
syms = [p.rstrip("/").split("/")[-1] for p in listing("data/futures/um/monthly/klines/")]
print("um symbols", len(syms))
pat = re.compile(r"^(XAU|XAG|PAXG|GOLD|NVDA|TSLA|AAPL|GOOG|SPY|SPX|SP5|QQQ|US500|CL|WTI|OIL|BZ|USO|SPCX|SPACE|MSFT|META|AMZN|COIN|MSTR|HOOD|INTC|NAS|NDX)")
c = [s for s in syms if pat.match(s) and s.endswith(("USDT", "USDC", "USD1"))]; print("candidates", c)
def months(s):
    x = L.fetch(f"https://s3-ap-northeast-1.amazonaws.com/data.binance.vision?prefix=data/futures/um/monthly/klines/{s}/1m/").decode()
    k = sorted(set(re.findall(r"1m-(\d{4}-\d{2})\.zip<", x))); return (k[0], k[-1], len(k)) if k else None
for s in c: print(s, months(s))
sp = [p.rstrip("/").split("/")[-1] for p in listing("data/spot/monthly/klines/")]
print("spot candidates", [s for s in sp if pat.match(s) or s in ("NVDAXUSDT", "TSLAXUSDT", "AAPLXUSDT", "GOOGLXUSDT")])
for u in ("https://api.bybit.com/v5/market/kline?category=spot&symbol=NVDAXUSDT&interval=1&limit=2", "https://www.okx.com/api/v5/market/history-candles?instId=XAU-USDT-SWAP&bar=1m&limit=2",
          "https://api.kraken.com/0/public/OHLC?pair=NVDAxUSD&interval=1"):
    try: print(u.split("/")[2], urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=20).read()[:200])
    except Exception as e: print(u.split("/")[2], repr(e)[:100])
print("done")
