"""Public derivatives data of the last days in one place: open interest from Binance's daily files (with their time of publication), Deribit's
volatility index, near-the-money option trades of BTC and ETH since FROM. Research data only."""
import concurrent.futures as cf, io, json, os, time, urllib.request, urllib.error, zipfile
import numpy as np, pandas as pd
os.makedirs("pub", exist_ok=True); A = pd.Timestamp(os.environ.get("FROM", "2026-12-18")); now = int(time.time()); O = []; V = "https://data.binance.vision/data/futures/um/daily/metrics"


def raw(u, tries=5):
    err = None
    for k in range(tries):
        try: r = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=30); return r.read(), r.headers.get("Last-Modified")
        except urllib.error.HTTPError as e:
            err = e
            if e.code == 404: break
        except Exception as e: err = e
        time.sleep(1 + 2 * k)
    raise err


for d in pd.date_range(A, pd.Timestamp(now, unit="s").normalize()):
    for a in ("BTC", "ETH", "SOL", "XRP"):
        try: b, m = raw(f"{V}/{a}USDT/{a}USDT-metrics-{d.date()}.zip")
        except Exception as e: print(d.date(), a, repr(e)[:80]); continue
        z = zipfile.ZipFile(io.BytesIO(b)); x = pd.read_csv(z.open(z.namelist()[0])); t = (pd.to_datetime(x["create_time"]) - pd.Timestamp(0)).dt.total_seconds().round(-1).astype("int64") // 300 * 300; O.append(pd.DataFrame(dict(asset=a, t=t, oi=x["sum_open_interest"].astype(float))))
        if a == "BTC": print(d.date(), "rows", len(x), "published", m, "first", x["create_time"].iloc[0], "last", x["create_time"].iloc[-1], flush=True)
pd.concat(O).drop_duplicates(["asset", "t"]).to_parquet("pub/oi.parquet", index=False); R = []
for c in ("BTC", "ETH"):
    q = json.loads(raw(f"https://www.deribit.com/api/v2/public/get_volatility_index_data?currency={c}&start_timestamp={(now-900*3600)*1000}&end_timestamp={now*1000}&resolution=3600")[0])["result"]["data"]; R += [(c, int(x[0]) // 1000, float(x[4])) for x in q if x[0] // 1000 + 3600 <= now]
pd.DataFrame(R, columns=["ccy", "t", "c"]).to_parquet("pub/dvol.parquet", index=False)
M = {m: i + 1 for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}; EC = {}


def expiry(d):
    if d not in EC: EC[d] = int(pd.Timestamp(year=2000 + int(d[-2:]), month=M[d[-5:-2]], day=int(d[:-5]), hour=8, tz="UTC").timestamp())
    return EC[d]


def span(c, a, b, k=0):
    q = json.loads(raw(f"https://history.deribit.com/api/v2/public/get_last_trades_by_currency_and_time?currency={c}&kind=option&start_timestamp={a}&end_timestamp={b-1}&count=1000&sorting=asc")[0])["result"]["trades"]
    if len(q) >= 1000 and b - a > 2000 and k < 9: m = (a + b) // 2; return span(c, a, m, k + 1) + span(c, m, b, k + 1)
    return [(x["timestamp"] // 1000, expiry(x["instrument_name"].split("-")[1]), float(x["instrument_name"].split("-")[2].replace("d", ".")), x.get("iv") or 0., x["index_price"], x["amount"]) for x in q]


for c in ("BTC", "ETH"):
    S = range(int(A.timestamp()), now, 1200)
    with cf.ThreadPoolExecutor(8) as ex: T = [r for x in ex.map(lambda s: span(c, s * 1000, (s + 1200) * 1000), S) for r in x]
    d = pd.DataFrame(T, columns=["ts", "e", "k", "iv", "s", "a"]).astype(float); tau = (d.e - d.ts) / 86400; d = d[(tau < 10) & (tau > .02) & (d.iv > 5) & (d.iv < 400)]; d.to_parquet(f"pub/{c}_near.parquet", index=False, compression="zstd"); print(c, "near trades", len(d), pd.Timestamp(int(d.ts.max()), unit="s"), flush=True)
print("done")
