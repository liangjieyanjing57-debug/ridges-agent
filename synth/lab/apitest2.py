"""Size, speed and content of small public endpoints: CoinGecko's page of one derivatives exchange, Deribit's recent option trades. Research only."""
import gzip, json, time, urllib.request, urllib.error
def get(u, tries=1):
    t = time.time()
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json", "Accept-Encoding": "gzip"}), timeout=30); b = r.read(); n = len(b)
        if r.headers.get("Content-Encoding") == "gzip": b = gzip.decompress(b)
        print(u[:120], r.status, f"{n//1024} KB on the wire, {len(b)//1024} KB, {time.time()-t:.1f}s", {k: r.headers.get(k) for k in ("Age", "Cache-Control", "x-cache", "cf-cache-status")}, flush=True); return json.loads(b)
    except urllib.error.HTTPError as e: print(u[:120], "HTTP", e.code, e.read()[:150], flush=True)
    except Exception as e: print(u[:120], repr(e)[:150], flush=True)
for k in range(12):
    j = get("https://api.coingecko.com/api/v3/derivatives/exchanges/binance_futures?include_tickers=unexpired")
    if j:
        q = [x for x in j.get("tickers", []) if x.get("base") in ("BTC", "ETH", "SOL", "XRP") and x.get("target") == "USDT"]
        if k == 0: print("keys", list(j)[:20], "tickers", len(j.get("tickers", []))); print(q[:1])
        print(time.strftime("%H:%M:%S"), [(x["symbol"], x["last"], x.get("open_interest_usd"), x.get("last_traded")) for x in q if "PERP" in str(x.get("contract_type", "")).upper() or x["symbol"] in ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT")][:4], flush=True)
    time.sleep(30)
now = int(time.time() * 1000)
for c in ("BTC", "ETH"):
    j = get(f"https://www.deribit.com/api/v2/public/get_last_trades_by_currency_and_time?currency={c}&kind=option&start_timestamp={now-3600000}&end_timestamp={now}&count=1000&sorting=desc")
    if j: q = j["result"]["trades"]; print(c, "option trades of the last hour", len(q), "has_more", j["result"]["has_more"]); print(q[0])
    j = get(f"https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency={c}&kind=option")
    if j: print(c, "book summary", len(j["result"])); print(j["result"][0])
for s in ("BTCUSDT",):
    for u in (f"https://fapi.binance.com/futures/data/openInterestHist?symbol={s}&period=5m&limit=5", f"https://www.binance.com/futures/data/openInterestHist?symbol={s}&period=5m&limit=5", "https://api.hyperliquid.xyz/info"): get(u)
print("done")
