"""Fetch non-price feeds for SN50 research and write them as parquet under feeds_data/.

- Deribit option trades (BTC, ETH; history.deribit.com): timestamp, instrument, iv, index price, amount.
  Used to build short-dated ATM implied vol (the house model only uses 30-day DVOL).
- Hyperliquid hourly funding / premium history for BTC ETH SOL XRP HYPE.
- Binance USD-M 1-minute premium index klines (futures mark vs index basis) from data.binance.vision.

Env: START, END (YYYY-MM-DD, UTC, END inclusive).
"""
import io
import json
import os
import time
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone

import pandas as pd

OUT = "feeds_data"
UA = {"User-Agent": "sn50-research/1", "Content-Type": "application/json"}


def get(url, data=None, tries=6):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=None if data is None else json.dumps(data).encode(), headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except Exception as e:
            if i == tries - 1:
                raise
            print("retry", url[:120], type(e).__name__, str(e)[:120], flush=True)
            time.sleep(2 + 3 * i)


def ms(d):
    return int(datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)


def deribit_trades(ccy, t0, t1):
    rows, seen, start = [], set(), t0
    n_req = 0
    while start < t1:
        u = ("https://history.deribit.com/api/v2/public/get_last_trades_by_currency_and_time"
             f"?currency={ccy}&kind=option&start_timestamp={start}&end_timestamp={t1}&count=1000&sorting=asc")
        r = json.loads(get(u))["result"]
        n_req += 1
        tr = r.get("trades", [])
        new = 0
        for x in tr:
            if x["trade_id"] in seen:
                continue
            seen.add(x["trade_id"]); new += 1
            rows.append((x["timestamp"], x["instrument_name"], x.get("iv"), x.get("index_price"), x.get("price"),
                         x.get("amount"), x.get("direction"), x.get("mark_price")))
        if not tr or not r.get("has_more"):
            break
        last = tr[-1]["timestamp"]
        start = last if new else last + 1
        if n_req % 50 == 0:
            print(ccy, n_req, "requests", len(rows), "trades up to",
                  datetime.fromtimestamp(last / 1000, timezone.utc).isoformat(), flush=True)
        time.sleep(0.12)
    df = pd.DataFrame(rows, columns=["ts", "instrument", "iv", "index_price", "price", "amount", "direction", "mark_price"])
    print(ccy, "deribit option trades", len(df), "requests", n_req, flush=True)
    return df


def hl_funding(coin, t0, t1):
    rows, start = [], t0
    while start < t1:
        r = json.loads(get("https://api.hyperliquid.xyz/info", {"type": "fundingHistory", "coin": coin,
                                                                 "startTime": start, "endTime": t1}))
        if not r:
            break
        rows += [(x["time"], float(x["fundingRate"]), float(x["premium"])) for x in r]
        nxt = r[-1]["time"] + 1
        if nxt <= start or len(r) < 2:
            break
        start = nxt
        time.sleep(0.2)
    df = pd.DataFrame(rows, columns=["ts", "funding", "premium"]).drop_duplicates("ts")
    print(coin, "hyperliquid funding rows", len(df), flush=True)
    return df


def bn_premium(sym, days):
    parts = []
    for d in days:
        u = f"https://data.binance.vision/data/futures/um/daily/premiumIndexKlines/{sym}/1m/{sym}-1m-{d}.zip"
        try:
            z = zipfile.ZipFile(io.BytesIO(get(u, tries=3)))
        except Exception as e:
            print("missing", sym, d, type(e).__name__, flush=True)
            continue
        raw = pd.read_csv(z.open(z.namelist()[0]), header=None)
        if not str(raw.iloc[0, 0]).isdigit():
            raw = raw.iloc[1:]
        parts.append(pd.DataFrame({"ts": raw[0].astype("int64"), "open": raw[1].astype(float),
                                   "high": raw[2].astype(float), "low": raw[3].astype(float),
                                   "close": raw[4].astype(float)}))
    df = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    print(sym, "binance premium 1m rows", len(df), flush=True)
    return df


def bn_closes(sym, t0, t1):
    host = os.environ.get("BINANCE_API_HOST", "https://data-api.binance.vision")
    rows, start = [], t0
    while start < t1:
        r = json.loads(get(f"{host}/api/v3/klines?symbol={sym}&interval=1m&startTime={start}&endTime={t1 - 1}&limit=1000"))
        if not r:
            break
        rows += [(int(x[0]) // 1000, float(x[4])) for x in r]
        start = int(r[-1][0]) + 60_000
        time.sleep(0.05)
    c = pd.Series([x[1] for x in rows], index=pd.to_datetime([x[0] for x in rows], unit="s", utc=True)).sort_index()
    c = c[~c.index.duplicated()]
    print(sym, "binance 1m closes", len(c), c.index[0], c.index[-1], flush=True)
    return c


def build_iv_table(s, t0, t1):
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import ivsig
    cl, tr = {}, {}
    for c in ("BTC", "ETH"):
        cl[c] = bn_closes(f"{c}USDT", t0 - 6 * 86_400_000, t1).asfreq("1min").ffill()
        cl[c].rename("close").to_frame().reset_index(names="T").to_parquet(f"{OUT}/bn_close_{c}.parquet")
        tr[c] = pd.read_parquet(f"{OUT}/deribit_opt_{c}.parquet")
    end = min(cl["BTC"].index[-1], cl["ETH"].index[-1]).floor("5min")
    t = ivsig.build_table(tr, cl, pd.Timestamp(s) + pd.Timedelta(days=1), end.tz_localize(None))
    t.reset_index().to_parquet(f"{OUT}/iv_sig.parquet", index=False)
    print("iv table", t.shape, t.index[0], t.index[-1], flush=True)
    print(t.describe().round(3).to_string(), flush=True)


def main():
    s, e = os.environ["START"], os.environ["END"]
    t0, t1 = ms(s), ms(e) + 86_400_000
    days = []
    d = datetime.strptime(s, "%Y-%m-%d")
    while d <= datetime.strptime(e, "%Y-%m-%d"):
        days.append(d.strftime("%Y-%m-%d")); d += timedelta(days=1)
    os.makedirs(OUT, exist_ok=True)
    for c in ("HYPE", "BTC", "ETH", "SOL", "XRP"):
        try:
            hl_funding(c, t0, t1).to_parquet(f"{OUT}/hl_funding_{c}.parquet")
        except Exception as ex:
            print("hl fail", c, ex, flush=True)
    for c in ("BTC", "ETH", "SOL", "XRP"):
        try:
            bn_premium(f"{c}USDT", days).to_parquet(f"{OUT}/bn_premium_{c}.parquet")
        except Exception as ex:
            print("bn fail", c, ex, flush=True)
    for c in ("BTC", "ETH"):
        deribit_trades(c, t0, t1).to_parquet(f"{OUT}/deribit_opt_{c}.parquet")
    build_iv_table(s, t0, min(t1, int(time.time() * 1000)))


if __name__ == "__main__":
    main()
