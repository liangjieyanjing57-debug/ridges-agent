"""Deribit's public option trades (BTC, ETH), compact: near-the-money trades that expire within ten days one by one, and five-minute
totals of all option trades by time to expiry and side. MODE=dvol: hourly volatility index since 2022. Public data only."""
import concurrent.futures as cf, json, os, time, urllib.request
import numpy as np, pandas as pd
U = "https://history.deribit.com/api/v2/public/get_last_trades_by_currency_and_time"; os.makedirs("pub", exist_ok=True); CCY = os.environ.get("CCY", "BTC")
M = {m: i + 1 for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}; EC = {}


def js(u, tries=8):
    err = None
    for k in range(tries):
        try: return json.loads(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=30).read())["result"]
        except Exception as e: err = e; time.sleep(1 + 2 * k)
    print("fail", u[-90:], repr(err)[:100], flush=True); return None


def expiry(d):
    if d not in EC: EC[d] = int(pd.Timestamp(year=2000 + int(d[-2:]), month=M[d[-5:-2]], day=int(d[:-5]), hour=8, tz="UTC").timestamp())
    return EC[d]


def span(a, b, depth=0):
    """all option trades with a <= time < b (milliseconds)"""
    r = js(f"{U}?currency={CCY}&kind=option&start_timestamp={a}&end_timestamp={b-1}&count=1000&sorting=asc"); q = (r or {}).get("trades", [])
    if len(q) >= 1000 and b - a > 2000 and depth < 9: m = (a + b) // 2; return span(a, m, depth + 1) + span(m, b, depth + 1)
    return [(x["timestamp"], *x["instrument_name"].split("-")[1:4], x.get("iv") or np.nan, x["index_price"], x["amount"], x["price"], x["direction"]) for x in q]


if os.environ.get("MODE") == "dvol":
    R = []
    for c in ("BTC", "ETH"):
        for s in range(int(pd.Timestamp("2022-12-01").timestamp()), int(time.time()), 900 * 3600):
            q = js(f"https://www.deribit.com/api/v2/public/get_volatility_index_data?currency={c}&start_timestamp={s*1000}&end_timestamp={(s+900*3600)*1000}&resolution=3600"); R += [(c, int(x[0]) // 1000, *map(float, x[1:5])) for x in (q or {}).get("data", [])]
    d = pd.DataFrame(R, columns=["ccy", "t", "o", "h", "l", "c"]).drop_duplicates(["ccy", "t"]).sort_values(["ccy", "t"]); d.to_parquet("pub/dvol1h.parquet", index=False); print(d.groupby("ccy").t.agg(["min", "max", "count"])); raise SystemExit
for MON in os.environ["MONTHS"].split(","):
    m0 = pd.Timestamp(MON + "-01"); m1 = min(m0 + pd.offsets.MonthBegin(1), pd.Timestamp(int(time.time()) // 3600 * 3600, unit="s")); t0 = time.time(); S = np.arange(int(m0.timestamp()), int(m1.timestamp()), 1200) * 1000
    with cf.ThreadPoolExecutor(8) as ex: R = [r for x in ex.map(lambda s: span(int(s), int(s) + 1200000), S) for r in x]
    d = pd.DataFrame(R, columns=["ts", "ex", "k", "cp", "iv", "s", "a", "p", "side"]); d["e"] = d.ex.map(expiry); d["k"] = d.k.str.replace("d", ".").astype(float); d["ts"] = d.ts // 1000; tau = (d.e - d.ts) / 86400; d["buy"] = (d.side == "buy").astype("int8"); d["call"] = (d.cp == "C").astype("int8")
    z = np.log(d.k / d.s) / (d.iv.clip(5, 400) / 100 * np.sqrt(np.maximum(tau, .02) / 365)); d["z"] = z; near = (tau < 10) & (tau > .02) & (d.iv > 5) & (d.iv < 400) & (z.abs() < 1.6)
    n = d.loc[near, ["ts", "e", "k", "iv", "s", "a", "p", "buy", "call"]].astype({"ts": "int32", "e": "int32", "k": "float32", "iv": "float32", "s": "float32", "a": "float32", "p": "float32"}); n.to_parquet(f"pub/{CCY}_{MON}_near.parquet", index=False, compression="zstd")
    d["b"] = np.select([tau < 2, tau < 10], [0, 1], 2); d["t5"] = d.ts // 300 * 300; d["usd"] = d.a * d.p * d.s; f = d.groupby(["t5", "b", "buy"]).agg(n=("a", "size"), a=("a", "sum"), usd=("usd", "sum")).reset_index().astype({"n": "int32", "a": "float32", "usd": "float32", "b": "int8"}); f.to_parquet(f"pub/{CCY}_{MON}_flow.parquet", index=False, compression="zstd")
    print(CCY, MON, "trades", len(d), "near", len(n), f"{time.time()-t0:.0f}s", flush=True)
print("done")
