"""Public one-minute bars of other spot venues (Coinbase, Upbit, Kraken, OKX) and five-minute bars of index and commodity futures, December 2026. Research data only."""
import concurrent.futures as cf, json, os, time, urllib.request, urllib.error
import pandas as pd
os.makedirs("pub", exist_ok=True); A = int(pd.Timestamp(os.environ.get("FROM", "2026-11-30"), tz="UTC").timestamp()); now = int(time.time()) // 60 * 60; t0 = time.time(); C = ["BTC", "ETH", "SOL", "XRP"]


def get(u, tries=6):
    err = ""
    for i in range(tries):
        try: return json.loads(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)", "Accept": "application/json"}), timeout=30).read())
        except urllib.error.HTTPError as e: err = f"{e.code} {e.read()[:100]!r}"
        except Exception as e: err = repr(e)[:100]
        time.sleep(.8 + 1.5 * i)
    print("failed", u[:110], err, flush=True); return None


def run(f, xs, n):
    with cf.ThreadPoolExecutor(n) as ex: return [y for q in ex.map(f, xs) for y in (q or [])]


iso = lambda s: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(s)); o = []
for a in C:
    q = run(lambda s: [(a, int(r[0]), float(r[2]), float(r[1]), float(r[4]), float(r[5])) for r in get(f"https://api.exchange.coinbase.com/products/{a}-USD/candles?granularity=60&start={iso(s)}&end={iso(s + 299 * 60)}") or []], range(A, now, 300 * 60), 4); print("coinbase", a, len(q), f"{time.time()-t0:.0f}s", flush=True); o += q
pd.DataFrame(o, columns=["asset", "t", "high", "low", "close", "volume"]).drop_duplicates(["asset", "t"]).to_parquet("pub/coinbase.parquet", index=False, compression="zstd"); o = []
for a in C:
    q = run(lambda e: [(a, int(pd.Timestamp(r["candle_date_time_utc"], tz="UTC").timestamp()), r["high_price"], r["low_price"], r["trade_price"], r["candle_acc_trade_volume"]) for r in get(f"https://api.upbit.com/v1/candles/minutes/1?market=KRW-{a}&count=200&to={iso(e)}") or []], range(A + 200 * 60, now + 200 * 60, 200 * 60), 3); print("upbit", a, len(q), f"{time.time()-t0:.0f}s", flush=True); o += q
pd.DataFrame(o, columns=["asset", "t", "high", "low", "close", "volume"]).drop_duplicates(["asset", "t"]).to_parquet("pub/upbit.parquet", index=False, compression="zstd"); o = []
for a in C:
    q = run(lambda e: [(a, int(r[0]) // 1000, float(r[2]), float(r[3]), float(r[4]), float(r[6])) for r in (get(f"https://www.okx.com/api/v5/market/history-candles?instId={a}-USDT-SWAP&bar=1m&limit=100&after={e * 1000}") or {}).get("data", [])], range(A + 6000, now + 6000, 6000), 4); print("okx swap", a, len(q), f"{time.time()-t0:.0f}s", flush=True); o += q
pd.DataFrame(o, columns=["asset", "t", "high", "low", "close", "volume"]).drop_duplicates(["asset", "t"]).to_parquet("pub/okxswap.parquet", index=False, compression="zstd"); o = []
for s in ("ES=F", "NQ=F", "GC=F", "CL=F", "ZN=F", "^VIX", "DX-Y.NYB", "6J=F", "BTC=F", "MSTR", "COIN", "IBIT"):
    j = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{s}?interval=5m&range=30d&includePrePost=true"); r = ((j or {}).get("chart") or {}).get("result") or []
    if not r: continue
    q = r[0]["indicators"]["quote"][0]; x = pd.DataFrame(dict(sym=s, t=r[0]["timestamp"], high=q["high"], low=q["low"], close=q["close"], volume=q["volume"])).dropna(subset=["close"]); print("yahoo", s, len(x), pd.Timestamp(int(x.t.min()), unit="s"), flush=True); o.append(x)
if o: pd.concat(o).to_parquet("pub/yahoo.parquet", index=False, compression="zstd")
print("done", f"{time.time()-t0:.0f}s")
