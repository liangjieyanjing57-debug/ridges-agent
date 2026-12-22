"""Long-history crypto data (public Binance dumps) and forecast-time features. No scoring code here.

Conventions (as in modeling.py): the scored price P(T) is the close of the 1-minute candle that OPENS at T, so the scored
return over h minutes is log c[M+h] / c[M] with M the minute index of T. A forecast sent before T can use candles up to
the one opening at M-2 (closed one minute before T). Every feature below ends at M-2.
"""
import concurrent.futures as cf, io, json, os, time, urllib.error, urllib.request, zipfile
import numpy as np, pandas as pd

V = "https://data.binance.vision/data"
API = "https://data-api.binance.vision/api/v3/klines"
B = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"
DIR = "labdata"
COLS = ["t", "open", "high", "low", "close", "volume", "ct", "qv", "trades", "tbv", "tbq", "ig"]


def fetch(u, tries=5):
    for i in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=180).read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            err = e
        except Exception as e:
            err = e
        time.sleep(2 + 3 * i)
    raise err


def _parse(raw):
    z = zipfile.ZipFile(io.BytesIO(raw))
    d = pd.read_csv(z.open(z.namelist()[0]), header=None, names=COLS, low_memory=False)
    if not str(d["t"].iloc[0]).isdigit():
        d = d.iloc[1:]
    d = d[["t", "high", "low", "close", "volume", "trades", "tbv"]].astype(float)
    t = d["t"].to_numpy()
    d["t"] = np.where(t > 1e14, t // 1_000_000, t // 1000).astype("int64")
    return d.astype({c: "float32" for c in ("volume", "trades", "tbv")})


def load(asset, m0="2023-01", market="spot", last_day="2026-12-21"):
    """Minute bars on a full minute grid (missing minutes: close carried, no trades), cached per asset."""
    f = f"{DIR}/{asset}_{market}_{m0}_{last_day}.parquet"
    if os.path.exists(f):
        return pd.read_parquet(f)
    base = f"{V}/spot" if market == "spot" else f"{V}/futures/um"
    months = [str(p) for p in pd.period_range(m0, "2026-11", freq="M")]
    days = [str(x.date()) for x in pd.date_range("2026-12-01", last_day)]
    us = [f"{base}/monthly/klines/{asset}USDT/1m/{asset}USDT-1m-{m}.zip" for m in months] + \
         [f"{base}/daily/klines/{asset}USDT/1m/{asset}USDT-1m-{x}.zip" for x in days]
    with cf.ThreadPoolExecutor(8) as ex:
        raws = list(ex.map(fetch, us))
    miss = [u.rsplit("/", 1)[1] for u, r in zip(us, raws) if r is None]
    d = pd.concat([_parse(r) for r in raws if r is not None], ignore_index=True).drop_duplicates("t").sort_values("t")
    if market == "spot" and miss:                 # days not dumped yet: from the public API
        s = int(d["t"].iloc[-1]) + 60
        end = int(pd.Timestamp(last_day, tz="UTC").timestamp()) + 86400
        rows = []
        while s < end:
            k = json.loads(fetch(f"{API}?symbol={asset}USDT&interval=1m&startTime={s*1000}&endTime={end*1000-1}&limit=1000"))
            if not k:
                break
            rows += [(r[0] // 1000, float(r[2]), float(r[3]), float(r[4]), float(r[5]), float(r[8]), float(r[9])) for r in k]
            s = k[-1][0] // 1000 + 60
        if rows:
            d = pd.concat([d, pd.DataFrame(rows, columns=["t", "high", "low", "close", "volume", "trades", "tbv"])], ignore_index=True)
    g = np.arange(int(d["t"].iloc[0]), int(d["t"].iloc[-1]) + 60, 60)
    d = d.drop_duplicates("t").set_index("t").reindex(g)
    na = d["close"].isna()
    d["close"] = d["close"].ffill()
    for c in ("high", "low"):
        d[c] = d[c].where(~na, d["close"])
    d[["volume", "trades", "tbv"]] = d[["volume", "trades", "tbv"]].fillna(0)
    d = d.reset_index(names="t")
    print(asset, market, "bars", len(d), "gaps filled", int(na.sum()), "missing files", miss[:5], flush=True)
    d.to_parquet(f, index=False)
    return d


class Bars:
    """Cumulative sums over the minute grid for O(1) window statistics."""

    def __init__(self, d):
        self.t0 = int(d["t"].iloc[0]); self.n = len(d)
        c = d["close"].to_numpy(float); self.lc = np.log(c)
        r = np.zeros(self.n); r[1:] = np.diff(self.lc)
        self.r = np.clip(r, -0.2, 0.2)
        cs = lambda x: np.concatenate([[0.0], np.cumsum(x)])
        self.c_r2 = cs(self.r ** 2)
        hl = np.log(np.maximum(d["high"].to_numpy(float), 1e-12) / np.maximum(d["low"].to_numpy(float), 1e-12))
        self.c_pk = cs(np.clip(hl, 0, 0.3) ** 2 / (4 * np.log(2)))
        self.c_abs = cs(np.abs(self.r))
        self.c_tr = cs(d["trades"].to_numpy(float)); self.c_v = cs(d["volume"].to_numpy(float) * c)
        self.c_tb = cs(d["tbv"].to_numpy(float) * c)

    def idx(self, T):
        return (np.asarray(T, "int64") - self.t0) // 60

    def win(self, cum, a, b):
        """mean over bars a..b inclusive (index arrays), NaN if out of range"""
        ok = (a >= 1) & (b < self.n) & (b >= a)
        a_, b_ = np.where(ok, a, 1), np.where(ok, b, 1)
        return np.where(ok, (cum[b_ + 1] - cum[a_]) / (b_ - a_ + 1), np.nan)


LAGS = [2, 5, 10, 15, 30, 60, 120, 240, 480, 1440, 2880, 10080, 40320]
EPS = 1e-10          # floor of the mean 1-minute variance (0.1 bp per minute)
lg = lambda x: np.log(np.maximum(x, 0) + EPS)


def features(bars, T, h, btc=None, last=2):
    """DataFrame of features at forecast time for rounds T (unix s) and horizon h (minutes), plus targets.
    base = log mean 1-minute variance of the last day; everything variance-like is expressed relative to it."""
    M = bars.idx(T); e = M - last
    f = {}
    base = lg(bars.win(bars.c_r2, e - 1439, e)); f["_base"] = base
    for k in LAGS:
        if k != 1440:
            f[f"rv{k}"] = lg(bars.win(bars.c_r2, e - k + 1, e)) - base
    for k in (2, 5, 15, 60, 240):
        f[f"pk{k}"] = lg(bars.win(bars.c_pk, e - k + 1, e)) - base
    for k in (15, 60, 240, 1440):                    # jumpiness: bipower-like ratio (mean abs)^2 / variance
        a = bars.win(bars.c_abs, e - k + 1, e)
        f[f"jmp{k}"] = np.log((a ** 2 + EPS) / (bars.win(bars.c_r2, e - k + 1, e) + EPS))
    # seasonal level of the target window and of the recent windows: same clock time on earlier days / weeks
    def seas(a0, b0, shifts):
        x = np.stack([lg(bars.win(bars.c_r2, M + a0 - s, M + b0 - s)) for s in shifts])
        with np.errstate(all="ignore"):
            return np.nanmean(x, axis=0)
    d0 = 1 if h < 1430 else 2                         # the window one day earlier must already be over
    days = [1440 * k for k in range(d0, d0 + 5)]; days20 = [1440 * k for k in range(d0, d0 + 20)]
    weeks = [10080 * k for k in (1, 2, 3, 4)]; weeks8 = [10080 * k for k in range(1, 9)]
    f["sT_d5"] = seas(1, h, days) - base; f["sT_d20"] = seas(1, h, days20) - base
    f["sT_w4"] = seas(1, h, weeks) - base; f["sT_w8"] = seas(1, h, weeks8) - base
    f["sT_1d"] = lg(bars.win(bars.c_r2, M + 1 - 1440 * d0, M + h - 1440 * d0)) - base
    for k in (15, 60, 240):
        f[f"sR{k}_d20"] = f[f"rv{k}"] - (seas(-last - k + 1, -last, days20) - base)     # recent vs its own seasonal
    for k in (5, 15, 60, 240):                        # activity against the same clock time in the last 20 days
        for nme, cum in (("tr", bars.c_tr), ("vo", bars.c_v)):
            now = np.log(bars.win(cum, e - k + 1, e) + 1e-3)
            ref = np.nanmean(np.stack([np.log(bars.win(cum, e - k + 1 - s, e - s) + 1e-3) for s in days20]), axis=0)
            f[f"{nme}{k}"] = now - ref
    sd = np.exp(0.5 * base)
    lc = bars.lc; ok = (e - 1440 >= 0) & (M + h < bars.n)
    e_ = np.where(ok, e, 1440); M_ = np.where(ok, M, 1441)
    for k in (1, 5, 15, 60, 240, 1440):
        x = (lc[e_] - lc[e_ - k]) / (sd * np.sqrt(k)); f[f"ret{k}"] = np.clip(np.where(ok, x, np.nan), -8, 8)
        f[f"aret{k}"] = np.abs(f[f"ret{k}"])
    for k in (15, 60):
        f[f"imb{k}"] = 2 * bars.win(bars.c_tb, e - k + 1, e) / np.maximum(bars.win(bars.c_v, e - k + 1, e), 1e-9) - 1
    if btc is not None:
        eb = btc.idx(T) - last; bb = lg(btc.win(btc.c_r2, eb - 1439, eb))
        for k in (5, 15, 60, 240):
            f[f"b_rv{k}"] = lg(btc.win(btc.c_r2, eb - k + 1, eb)) - bb
            f[f"b_pk{k}"] = lg(btc.win(btc.c_pk, eb - k + 1, eb)) - bb
        okb = (eb >= 60) & (eb < btc.n); eb_ = np.where(okb, eb, 60)
        for k in (5, 15, 60):
            f[f"b_ret{k}"] = np.where(okb, np.clip((btc.lc[eb_] - btc.lc[eb_ - k]) / np.exp(.5 * bb) / np.sqrt(k), -8, 8), np.nan)
    t = pd.to_datetime(np.asarray(T, "int64"), unit="s", utc=True); ny = t.tz_convert("America/New_York")
    f["utc_min"] = t.hour * 60 + t.minute; f["ny_min"] = ny.hour * 60 + ny.minute; f["dow"] = t.dayofweek
    f["dom"] = t.day; f["mo_end"] = (t.month == 12) * t.day      # end-of-year lull shows up through day of December
    X = pd.DataFrame(f)
    X["_rvT"] = lg(bars.win(bars.c_r2, M + 1, M + h))           # realised mean 1-minute variance of the scored window
    X["_ret"] = np.where(ok, lc[np.minimum(M_ + h, bars.n - 1)] - lc[M_], np.nan)
    X["_T"] = np.asarray(T, "int64"); X["_h"] = h
    return X


EDGES = np.arange(-6.0, 6.0001, 0.4)


def bin_probs(cdf, s_h):
    """32 bin probabilities for a predictive cdf function of the log return, bins in z = r / s_h (arrays of rows)."""
    c = np.stack([cdf(e * s_h) for e in EDGES], axis=1)
    c = np.concatenate([np.zeros((len(s_h), 1)), c, np.ones((len(s_h), 1))], axis=1)
    return np.maximum(np.diff(c, axis=1), 0)


kt = lambda p: (1000 * p + 0.5) / 1016.0
