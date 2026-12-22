"""Hourly option-implied volatility by time to expiry from Deribit's public trade history (BTC, ETH): at every full hour, the median
implied volatility of near-the-money option trades of the last two hours, per expiry. Public data only."""
import concurrent.futures as cf, json, math, os, sys, time, urllib.request
import numpy as np, pandas as pd
CCY = os.environ["CCY"]; U = "https://history.deribit.com/api/v2/public/get_last_trades_by_currency_and_time"
M = {m: i + 1 for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}


def get(a, b, n=1000):
    for k in range(6):
        try: return json.loads(urllib.request.urlopen(urllib.request.Request(f"{U}?currency={CCY}&kind=option&start_timestamp={a*1000}&end_timestamp={b*1000}&count={n}&sorting=desc", headers={"User-Agent": "Mozilla/5.0"}), timeout=30).read())["result"]["trades"]
        except Exception as e: err = e; time.sleep(1 + 2 * k)
    print("fail", a, repr(err)[:100], flush=True); return []


def expiry(s):
    d = s.split("-")[1]; return int(pd.Timestamp(year=2000 + int(d[-2:]), month=M[d[-5:-2]], day=int(d[:-5]), hour=8, tz="UTC").timestamp())


def one(t):
    q = get(t - 7200, t); rows = []
    if not q: return rows
    d = pd.DataFrame({"e": [expiry(x["instrument_name"]) for x in q], "k": [float(x["instrument_name"].split("-")[2].replace("d", ".")) for x in q], "iv": [x.get("iv") or np.nan for x in q], "s": [x["index_price"] for x in q], "a": [x["amount"] for x in q], "t": [x["timestamp"] // 1000 for x in q]}); d = d[(d["iv"] > 5) & (d["iv"] < 400)]
    for e, g in d.groupby("e"):
        tau = (e - t) / 86400
        if not 0.02 < tau < 45: continue
        z = np.log(g["k"] / g["s"]) / (g["iv"] / 100 * np.sqrt(np.maximum(tau, .05) / 365)); n = g[np.abs(z) < .75]
        if len(n) >= 2: rows.append((t, e, float(np.average(n["iv"], weights=np.minimum(n["a"], n["a"].quantile(.9)) + 1e-9)), float(n["iv"].median()), len(n)))
    return rows


os.makedirs("pub", exist_ok=True)
for MON in os.environ["MONTHS"].split(","):
    m0 = pd.Timestamp(MON + "-01", tz="UTC"); m1 = min(m0 + pd.offsets.MonthBegin(1), pd.Timestamp("2026-12-22", tz="UTC")); H = np.arange(int(m0.timestamp()), int(m1.timestamp()), 3600); t0 = time.time()
    with cf.ThreadPoolExecutor(6) as ex: R = [r for x in ex.map(one, H) for r in x]
    D = pd.DataFrame(R, columns=["t", "e", "iv", "ivm", "n"]); D.to_parquet(f"pub/{CCY}_{MON}.parquet", index=False); print(f"  h0 {CCY} {MON} hours {len(H)} with data {D['t'].nunique()} rows {len(D)} {time.time()-t0:.0f}s", flush=True)
print("done")
