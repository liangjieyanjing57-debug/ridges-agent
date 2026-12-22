"""Public market data of the last weeks in one place, for offline tests: Binance spot one-minute bars (five coins, 62 days), Binance
second bars condensed to 15-second blocks (four coins, last DAYS_S days), Deribit volatility index, Hyperliquid one-minute candles."""
import concurrent.futures as cf, json, os, sys, time, urllib.request
import numpy as np, pandas as pd
sys.path[:0] = ["synth/lab", "synth/nf"]
import clib as L, v3lib as V3
os.makedirs("pub", exist_ok=True); now = int(time.time()) // 60 * 60 - 60; DS = int(os.environ.get("DAYS_S", "4")); t0 = time.time()
B = L.API; get = lambda u: json.loads(L.fetch(u))


def minutes(a):
    s, out = now - 62 * 86400, []
    spans = [(x, min(x + 60000, now)) for x in range(s, now, 60000)]
    with cf.ThreadPoolExecutor(6) as ex: R = list(ex.map(lambda q: get(f"{B}?symbol={a}USDT&interval=1m&startTime={q[0]*1000}&endTime={q[1]*1000-1}&limit=1000"), spans))
    d = pd.DataFrame([(r[0] // 1000, float(r[2]), float(r[3]), float(r[4]), float(r[5]), float(r[8]), float(r[9])) for k in R for r in k], columns=["t", "high", "low", "close", "volume", "trades", "tbv"]).drop_duplicates("t").sort_values("t"); d["asset"] = a; return d


def seconds(a):
    e = now // 86400 * 86400 + (now % 86400) // 900 * 900; s = (e // 86400 - DS) * 86400; spans = [(x, min(x + 1000, e)) for x in range(s, e, 1000)]
    with cf.ThreadPoolExecutor(6) as ex: R = list(ex.map(lambda q: get(f"{B}?symbol={a}USDT&interval=1s&startTime={q[0]*1000}&endTime={q[1]*1000-1}&limit=1000"), spans))
    k = np.array([(r[0] // 1000, float(r[2]), float(r[3]), float(r[4]), float(r[7]), float(r[8]), float(r[10])) for q in R for r in q], float); k = k[np.unique(k[:, 0], return_index=True)[1]]
    if k[0, 0] > s: k = np.vstack([[s, *([k[0, 3]] * 3), 0, 0, 0], k])
    if k[-1, 0] < e - 1: k = np.vstack([k, [e - 1, *([k[-1, 3]] * 3), 0, 0, 0]])
    d = V3.blocks(*k.T); d["asset"] = a; print(a, "blocks", len(d), pd.Timestamp(s, unit="s"), pd.Timestamp(e, unit="s"), f"{time.time()-t0:.0f}s", flush=True); return d


m = pd.concat([minutes(a) for a in ("BTC", "ETH", "SOL", "XRP", "HYPE")]); m.to_parquet("pub/min.parquet", index=False, compression="zstd"); print("minutes", m.groupby("asset").size().to_dict(), pd.Timestamp(int(m.t.max()), unit="s"), f"{time.time()-t0:.0f}s", flush=True)
pd.concat([seconds(a) for a in V3.MAJ]).to_parquet("pub/blocks.parquet", index=False, compression="zstd"); D = []
for c in ("BTC", "ETH"):
    for x in range(now - 20 * 86400, now, 30 * 3600 * 10): j = get(f"https://www.deribit.com/api/v2/public/get_volatility_index_data?currency={c}&start_timestamp={x*1000}&end_timestamp={min(now, x+300*3600)*1000}&resolution=3600"); D += [(c, int(r[0]) // 1000, float(r[4])) for r in j["result"]["data"]]
pd.DataFrame(D, columns=["ccy", "t", "v"]).drop_duplicates(["ccy", "t"]).sort_values(["ccy", "t"]).to_parquet("pub/dvol.parquet", index=False); H = []
for a, c in {"XAU": "xyz:GOLD", "NVDAX": "xyz:NVDA", "TSLAX": "xyz:TSLA", "AAPLX": "xyz:AAPL", "GOOGLX": "xyz:GOOGL", "SP500": "xyz:SP500", "SPCX": "xyz:SPCX", "WTIOIL": "xyz:CL"}.items():
    s = (now - 4980 * 60) * 1000
    while True:
        r = json.loads(urllib.request.urlopen(urllib.request.Request("https://api.hyperliquid.xyz/info", data=json.dumps({"type": "candleSnapshot", "req": {"coin": c, "interval": "1m", "startTime": s, "endTime": now * 1000}}).encode(), headers={"Content-Type": "application/json"}), timeout=30).read())
        if not r: break
        H += [(a, int(x["t"]) // 1000, float(x["c"])) for x in r]; n = int(r[-1]["t"]) + 60000
        if n <= s or len(r) < 500 or n >= now * 1000: break
        s = n
        time.sleep(.3)
H = pd.DataFrame(H, columns=["asset", "t", "close"]).drop_duplicates(["asset", "t"]); H.to_parquet("pub/hl.parquet", index=False, compression="zstd"); print("candles", H.groupby("asset").size().to_dict(), f"{time.time()-t0:.0f}s"); print("done")
