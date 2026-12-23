"""which public market-data interfaces answer from here (a machine in the US)? status, size and the first bytes only"""
import json, os, time, urllib.request
os.makedirs("pub", exist_ok=True); now = int(time.time()); out = []
U = {"binance futures oi": "https://fapi.binance.com/futures/data/openInterestHist?symbol=BTCUSDT&period=5m&limit=5",
 "binance futures klines": "https://fapi.binance.com/fapi/v1/klines?symbol=BTCUSDT&interval=1m&limit=2",
 "binance vision depth": "https://data-api.binance.vision/api/v3/depth?symbol=BTCUSDT&limit=5",
 "bybit oi": "https://api.bybit.com/v5/market/open-interest?category=linear&symbol=BTCUSDT&intervalTime=5min&limit=5",
 "okx oi hist": "https://www.okx.com/api/v5/rubik/stat/contracts/open-interest-history?instId=BTC-USDT-SWAP&period=5m&limit=5",
 "okx oi now": "https://www.okx.com/api/v5/public/open-interest?instType=SWAP&instId=BTC-USDT-SWAP",
 "gate stats": f"https://api.gateio.ws/api/v4/futures/usdt/contract_stats?contract=BTC_USDT&interval=5m&limit=5",
 "gate stats old": f"https://api.gateio.ws/api/v4/futures/usdt/contract_stats?contract=BTC_USDT&interval=5m&limit=5&from={now-400*86400}",
 "gate stats 2023": f"https://api.gateio.ws/api/v4/futures/usdt/contract_stats?contract=BTC_USDT&interval=1h&limit=5&from=1680000000",
 "kraken futures oi": f"https://futures.kraken.com/api/charts/v1/analytics/PF_XBTUSD/open-interest?since={now-3600}&interval=300",
 "kraken futures oi 2023": "https://futures.kraken.com/api/charts/v1/analytics/PF_XBTUSD/open-interest?since=1680000000&interval=300",
 "bitget oi": "https://api.bitget.com/api/v2/mix/market/open-interest?symbol=BTCUSDT&productType=usdt-futures",
 "deribit dvol 1m": f"https://www.deribit.com/api/v2/public/get_volatility_index_data?currency=BTC&start_timestamp={(now-600)*1000}&end_timestamp={now*1000}&resolution=60",
 "deribit book summary": "https://www.deribit.com/api/v2/public/get_book_summary_by_instrument?instrument_name=BTC-PERPETUAL",
 "bitmex oi": "https://www.bitmex.com/api/v1/instrument?symbol=XBTUSD&columns=openInterest,openValue",
 "htx oi hist": "https://api.hbdm.com/linear-swap-api/v1/swap_his_open_interest?contract_code=BTC-USDT&period=60min&amount_type=1&size=5",
 "mexc oi": "https://contract.mexc.com/api/v1/contract/ticker?symbol=BTC_USDT",
 "coinalyze": "https://api.coinalyze.net/v1/exchanges"}
for n, u in U.items():
    try: r = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=20); b = r.read(); s = f"{r.status} {len(b)} {b[:260]!r}"
    except urllib.error.HTTPError as e: s = f"HTTP {e.code} {e.read()[:160]!r}"
    except Exception as e: s = f"ERR {e!r}"[:200]
    print(f"{n:24s} {s}", flush=True); out.append(f"{n}\t{s}")
r = urllib.request.Request("https://api.hyperliquid.xyz/info", data=json.dumps({"type": "metaAndAssetCtxs"}).encode(), headers={"Content-Type": "application/json"}); j = json.loads(urllib.request.urlopen(r, timeout=20).read()); print("hyperliquid", j[0]["universe"][0], j[1][0]); open("pub/apitest.txt", "w").write("\n".join(out))
