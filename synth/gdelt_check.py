"""Does news volume while the US market is closed predict the size of the next session's move (beyond yesterday's)?
GDELT DOC 2.0 timelinevolraw (free, no key, 15-min bins) vs Hyperliquid 1-min closes of the equity-type assets."""
import io, json, time, urllib.request, urllib.parse
import numpy as np, pandas as pd, pyarrow.parquet as pq
B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/bx_pot_credit/px1m.parquet"
Q = {"TSLAX": '"Tesla"', "NVDAX": '"Nvidia"', "AAPLX": '"Apple Inc" OR "iPhone"', "GOOGLX": '"Alphabet" OR "Google"'}
px = pq.read_table(io.BytesIO(urllib.request.urlopen(B, timeout=300).read())).to_pandas()
out = []
for a, q in Q.items():
    u = ("https://api.gdeltproject.org/api/v2/doc/doc?" + urllib.parse.urlencode(
        {"query": q + " sourcelang:english", "mode": "timelinevolraw", "format": "json",
         "startdatetime": "20261115000000", "enddatetime": "20261221000000"}))
    js = None
    for k in range(6):
        try:
            js = json.loads(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "sn50-research"}), timeout=120).read()); break
        except Exception as e:
            print("GDELT_RETRY", a, k, type(e).__name__, str(e)[:80], flush=True); time.sleep(45 * (k + 1))
    if js is None:
        print("GDELT_ERR", a); continue
    ser = js["timeline"][0]["data"]
    n = pd.Series([x["value"] for x in ser], index=pd.to_datetime([x["date"] for x in ser], utc=True)).sort_index()
    print("GDELT", a, "bins", len(n), n.index.min(), n.index.max(), "median/15min", float(n.median()))
    d = px[px.asset == a]; c = pd.Series(d.close.values, index=pd.to_datetime(d.minute_ts, unit="s", utc=True)).sort_index()
    c = c[~c.index.duplicated()].asfreq("1min").ffill(); r2 = np.log(c).diff().fillna(0) ** 2
    days = pd.bdate_range(c.index[0].normalize() + pd.Timedelta(days=3), c.index[-1].normalize() - pd.Timedelta(days=1), tz="UTC")
    rows = []
    for D in days:
        prev = D - pd.offsets.BDay(1)
        t_close_prev = prev + pd.Timedelta(hours=21); t_open = D + pd.Timedelta(hours=14, minutes=30); t_close = D + pd.Timedelta(hours=21)
        rv = float(r2[t_close_prev:t_close].sum()); rv_prev = float(r2[t_close_prev - pd.Timedelta(days=1 if prev.dayofweek < 4 or True else 3):t_close_prev].sum())
        npre = float(n[t_close_prev:t_open].sum()); hours = (t_open - t_close_prev).total_seconds() / 3600
        rows.append(dict(D=D, rv=rv, rv_prev=rv_prev, news=npre / hours))
    g = pd.DataFrame(rows); g = g[(g.rv > 0) & (g.rv_prev > 0) & (g.news > 0)]
    g["y"] = np.log(g.rv); g["x1"] = np.log(g.rv_prev); g["x2"] = np.log(g.news / g.news.median())
    Y = g.y.values
    def r2f(cols):
        X = np.column_stack([np.ones(len(Y))] + [g[k].values for k in cols]); b = np.linalg.lstsq(X, Y, rcond=None)[0]; e = Y - X @ b
        return 1 - e.var() / Y.var(), b
    a1, _ = r2f(["x1"]); a2, b2 = r2f(["x1", "x2"])
    print(f"RESULT {a} days {len(g)} corr(news, rv) {g[['x2','y']].corr().iloc[0,1]:+.2f} | R2 prev-day {a1:.2f} -> +news {a2:.2f} (news coef {b2[-1]:+.2f})")
    out.append(g.assign(asset=a))
    time.sleep(30)
