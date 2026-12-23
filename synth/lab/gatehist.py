"""Public open interest of other venues that answer from the US: Gate contract statistics (180 days, 5 min), OKX (5 min: 5 days, 1 h: 60 days). Research data only."""
import concurrent.futures as cf, json, os, time, urllib.request, urllib.error
import numpy as np, pandas as pd
os.makedirs("pub", exist_ok=True); now = int(time.time()) // 300 * 300; t0 = time.time(); C = ["BTC", "ETH", "SOL", "XRP", "HYPE"]


def get(u, tries=6):
    for i in range(tries):
        try: return json.loads(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"}), timeout=40).read())
        except urllib.error.HTTPError as e: err = f"{e.code} {e.read()[:150]!r}"
        except Exception as e: err = repr(e)[:150]
        time.sleep(1.5 + 2 * i)
    print("failed", u[-120:], err, flush=True); return None


for a in C:
    s0 = now - 179 * 86400 + 3600; S = list(range(s0, now, 300 * 100)); o = []
    with cf.ThreadPoolExecutor(4) as ex:
        for j in ex.map(lambda s: get(f"https://api.gateio.ws/api/v4/futures/usdt/contract_stats?contract={a}_USDT&interval=5m&limit=100&from={s}"), S): o += j or []
    x = pd.DataFrame(o).drop_duplicates("time").sort_values("time") if o else pd.DataFrame(); print("gate", a, x.shape, x.columns.tolist() if len(x) else "", pd.Timestamp(int(x.time.min()), unit="s") if len(x) else "", pd.Timestamp(int(x.time.max()), unit="s") if len(x) else "", f"{time.time()-t0:.0f}s", flush=True)
    if len(x): x.to_parquet(f"pub/gate_{a}.parquet", index=False, compression="zstd")
    for per, n in (("5m", 16), ("1H", 16)):
        o, end = [], None
        for _ in range(n):
            j = get(f"https://www.okx.com/api/v5/rubik/stat/contracts/open-interest-history?instId={a}-USDT-SWAP&period={per}&limit=100" + (f"&end={end}" if end else "")); d = (j or {}).get("data") or []
            if not d: break
            o += d; end = d[-1][0]; time.sleep(.25)
        y = pd.DataFrame(o, columns=["ts", "oi", "oiCcy", "oiUsd"]).astype(float).drop_duplicates("ts").sort_values("ts") if o else pd.DataFrame(); print("okx", a, per, y.shape, pd.Timestamp(int(y.ts.min()), unit="ms") if len(y) else "", f"{time.time()-t0:.0f}s", flush=True)
        if len(y): y.to_parquet(f"pub/okx_{a}_{per}.parquet", index=False)
