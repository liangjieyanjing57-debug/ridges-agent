"""Public derivatives tickers of CoinGecko (open interest by exchange), sampled for a few hours: format, refresh rate, agreement with the exchanges' own figures. Research data only."""
import json, os, time, urllib.request, urllib.error
import pandas as pd
os.makedirs("pub", exist_ok=True); t0 = time.time(); MIN = float(os.environ.get("MINUTES", "6")); STEP = float(os.environ.get("STEP", "60")); R = []; n = 0; C = ("BTC", "ETH", "SOL", "XRP", "HYPE")


def get(u, data=None):
    try: return json.loads(urllib.request.urlopen(urllib.request.Request(u, data=data, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json", "Content-Type": "application/json"}), timeout=30).read())
    except urllib.error.HTTPError as e: print(time.strftime("%H:%M:%S"), u[:70], "HTTP", e.code, e.read()[:120], flush=True)
    except Exception as e: print(time.strftime("%H:%M:%S"), u[:70], repr(e)[:120], flush=True)


while time.time() - t0 < MIN * 60:
    a = time.time(); j = get("https://api.coingecko.com/api/v3/derivatives"); n += 1
    if j:
        if n == 1: print("rows", len(j), "markets", sorted({x["market"] for x in j})[:60], flush=True); print([x for x in j if "inance" in x["market"] and x["symbol"].startswith("BTCUSDT")][:2], flush=True)
        for x in j:
            s = x["symbol"].upper().replace("-", "").replace("_", "").replace("/", "")
            if x.get("contract_type") == "perpetual" and any(s.startswith(c) for c in C) and any(m in x["market"] for m in ("Binance", "Bybit", "OKX", "Gate", "Bitget", "Hyperliquid")): R.append((int(a), x["market"], x["symbol"], float(x["price"] or 0), float(x["open_interest"] or 0), float(x["volume_24h"] or 0), int(x.get("last_traded_at") or 0)))
    k = get("https://www.okx.com/api/v5/public/open-interest?instType=SWAP") if n % 5 == 1 else None
    for x in (k or {}).get("data", []):
        if x["instId"] in [f"{c}-USDT-SWAP" for c in C]: R.append((int(a), "okx direct", x["instId"], 0., float(x["oiCcy"]), 0., int(x["ts"]) // 1000))
    if n in (2, 5, 30) or n % 60 == 0: q = [r for r in R if r[1].startswith("Binance") and r[2] == "BTCUSDT"]; print(n, "BTCUSDT last", q[-3:], flush=True)
    time.sleep(max(1, STEP - (time.time() - a)))
d = pd.DataFrame(R, columns=["at", "market", "symbol", "price", "oi", "vol24", "traded"]); d.to_parquet("pub/cg.parquet", index=False, compression="zstd"); print("rows", len(d), "samples", d["at"].nunique()); q = d[d.market.str.startswith("Binance") & d.symbol.isin(["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"])]; print(q.groupby("symbol").oi.agg(["nunique", "min", "max"])); print(d.groupby(["market", "symbol"]).oi.last().sort_values(ascending=False).head(30))
