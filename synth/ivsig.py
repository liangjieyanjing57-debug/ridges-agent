"""Short-dated implied-vol signal for the 24h crypto forecasts.

S = log( V_imp / (ew * 1440) )
  V_imp: implied variance over the next 24h, from the ATM implied vols of Deribit options traded in the last 3 hours
         (total variance interpolated between the expiries around now + 24h);
  ew:    EWMA (half-life 240 min) of squared 1-minute log returns of the same coin (BTC; ETH for ETH).
The 24h model scales its variance at horizon h by exp(k(h) * (S - mu)), mu = mean S over the previous 5 days
(or 0). Research 2026-11-23..12-19: adding S cut the error of the next-24h log realized variance by about a quarter
for BTC and ETH, and helped SOL, XRP and HYPE through BTC's S.
"""
import json
import math
import re
import time
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

YEAR_MIN = 365.0 * 1440
LOOK_MIN = 180
HL_MIN = 240.0
MU_DAYS = 5
MON = dict(JAN=1, FEB=2, MAR=3, APR=4, MAY=5, JUN=6, JUL=7, AUG=8, SEP=9, OCT=10, NOV=11, DEC=12)
_RX = re.compile(r"^[A-Z]+-(\d{1,2})([A-Z]{3})(\d{2})-([\d.]+)-([CP])$")


def prep_trades(df):
    """Deribit option trades (ts ms, instrument, iv %, index_price, amount) -> near-ATM rows with expiry/tau."""
    df = df.dropna(subset=["iv", "index_price"]).copy()
    exp, strike, ok = [], [], []
    for s in df["instrument"].astype(str):
        m = _RX.match(s)
        if not m:
            exp.append(0); strike.append(np.nan); ok.append(False); continue
        d, mo, y, k, _ = m.groups()
        exp.append(int(pd.Timestamp(2000 + int(y), MON[mo], int(d), 8, tz="UTC").timestamp() * 1000))
        strike.append(float(k)); ok.append(True)
    df["exp_ms"] = exp; df["K"] = strike
    df = df[np.array(ok)]
    df = df[(df["iv"] > 5) & (df["iv"] < 400)]
    tau = (df["exp_ms"] - df["ts"]) / 60000.0
    band = 0.012 * np.sqrt(np.maximum(tau / 1440.0, 0.25))
    df = df[(tau > 60) & (np.abs(np.log(df["K"] / df["index_price"])) < band)]
    return df.sort_values("ts").reset_index(drop=True)


def implied_var24(tr, t_ms, look_min=LOOK_MIN, h_min=1440):
    """Implied total variance over (t, t + h] from ATM trades in (t - look, t]; None if no usable expiry."""
    ts = tr["ts"].to_numpy()
    i0, i1 = np.searchsorted(ts, t_ms - look_min * 60000, "right"), np.searchsorted(ts, t_ms, "right")
    w = tr.iloc[i0:i1]
    if w.empty:
        return None
    pts = []
    for e, g in w.groupby("exp_ms"):
        tau = (e - t_ms) / 60000.0
        if tau < 120 or tau > 8 * 1440:
            continue
        iv = float(np.average(g["iv"], weights=np.clip(g["amount"].fillna(1.0).to_numpy(dtype=float), 1e-6, None))) / 100
        pts.append((tau, iv * iv * tau / YEAR_MIN))
    if not pts:
        return None
    pts.sort()
    taus = np.array([p[0] for p in pts]); ws = np.array([p[1] for p in pts])
    if h_min <= taus[0]:
        return float(ws[0] * h_min / taus[0])
    if h_min >= taus[-1]:
        return float(ws[-1] * h_min / taus[-1])
    return float(np.interp(h_min, taus, ws))


def ew_var(close, t, hl=HL_MIN, days=5):
    """EWMA of squared 1-min log returns using closes at or before t (pd.Series indexed by UTC minute)."""
    c = close[:t].iloc[-days * 1440 - 1:]
    r = np.diff(np.log(c.to_numpy(dtype=float)))
    r = r[np.isfinite(r)]
    if r.size < 600:
        return None
    w = 0.5 ** (np.arange(r.size)[::-1] / hl)
    return float(np.sum(w * r * r) / np.sum(w))


def signal(tr, close, t):
    """S at time t (pd.Timestamp UTC) from prepared trades and the coin's 1-min closes."""
    vi = implied_var24(tr, int(t.timestamp() * 1000))
    ew = ew_var(close, t)
    if vi is None or ew is None or vi <= 0 or ew <= 0:
        return None
    return math.log(vi / (ew * 1440.0))


def build_table(trades_by_ccy, close_by_ccy, start, end, step="5min", lag_min=5):
    """Replay table: for each grid time T, S computed with data up to T - lag (the miner submits ~4 min early),
    plus mu = mean of hourly S over the previous MU_DAYS days."""
    grid = pd.date_range(pd.Timestamp(start, tz="UTC"), pd.Timestamp(end, tz="UTC"), freq=step)
    out = pd.DataFrame(index=grid)
    for ccy, tr in trades_by_ccy.items():
        tr = prep_trades(tr)
        vals = [signal(tr, close_by_ccy[ccy], T - pd.Timedelta(minutes=lag_min)) for T in grid]
        s = pd.Series([np.nan if v is None else v for v in vals], index=grid)
        out[f"S_{ccy}"] = s
        hourly = s[s.index.minute == 0]
        mu = hourly.rolling(f"{MU_DAYS}D", min_periods=24).mean()
        out[f"mu_{ccy}"] = mu.reindex(grid, method="ffill")
    out.index.name = "T"
    return out


class TableGap:
    """Replay lookup: gap(asset, T) -> (S, mu) for the source coin at the last grid time <= T."""

    def __init__(self, path):
        self.t = pd.read_parquet(path)
        if "T" in self.t.columns:
            self.t = self.t.set_index("T")
        self.t.index = pd.DatetimeIndex(self.t.index)

    def __call__(self, asset, start):
        src = "ETH" if asset == "ETH" else "BTC"
        T = pd.Timestamp(start)
        T = T.tz_localize("UTC") if T.tzinfo is None else T
        i = self.t.index.searchsorted(T, "right") - 1
        if i < 0:
            return None
        row = self.t.iloc[i]
        if (T - self.t.index[i]) > pd.Timedelta(minutes=30):
            return None
        s, mu = row.get(f"S_{src}"), row.get(f"mu_{src}")
        if s is None or not np.isfinite(s):
            return None
        return float(s), (float(mu) if mu is not None and np.isfinite(mu) else None)


class LiveGap:
    """Live: Deribit option trades of the last 3 h (public API), closes from the miner's cache.
    Keeps an hourly history of S in ~/.synth_cache/iv_hist.json for mu. Never raises (returns None)."""

    API = "https://www.deribit.com/api/v2/public/get_last_trades_by_currency_and_time"

    def __init__(self, closes_fn, cache_dir="~/.synth_cache", ttl_s=240, seed_path=None):
        self.closes_fn = closes_fn
        self.dir = Path(cache_dir).expanduser(); self.dir.mkdir(parents=True, exist_ok=True)
        self.hist_path = self.dir / "iv_hist.json"
        self.ttl = ttl_s
        self.cache = {}
        try:
            self.hist = json.loads(self.hist_path.read_text())
        except Exception:
            self.hist = {}
        try:  # hourly S computed the same way from the research table, so mu is ready from the first round
            seed = json.loads(Path(seed_path).read_text()) if seed_path else {}
            for ccy, d in seed.items():
                for k, v in d.items():
                    self.hist.setdefault(ccy, {}).setdefault(k, v)
        except Exception:
            pass

    def _trades(self, ccy, t0, t1, budget_s=8.0):
        rows, start, t_start = [], t0, time.monotonic()
        for _ in range(20):
            if time.monotonic() - t_start > budget_s:
                raise TimeoutError("deribit fetch over budget")
            u = f"{self.API}?currency={ccy}&kind=option&start_timestamp={start}&end_timestamp={t1}&count=1000&sorting=asc"
            req = urllib.request.Request(u, headers={"User-Agent": "sn50-miner/1"})
            with urllib.request.urlopen(req, timeout=4) as r:
                res = json.loads(r.read())["result"]
            tr = res.get("trades", [])
            rows += [(x["timestamp"], x["instrument_name"], x.get("iv"), x.get("index_price"), x.get("amount"),
                      x["trade_id"]) for x in tr]
            if not tr or not res.get("has_more"):
                break
            start = tr[-1]["timestamp"]
        df = pd.DataFrame(rows, columns=["ts", "instrument", "iv", "index_price", "amount", "trade_id"])
        return df.drop_duplicates("trade_id")

    def _s(self, ccy):
        now = time.time()
        c = self.cache.get(ccy)
        if c and now - c[0] < self.ttl:
            return c[1]
        s = None
        try:
            t1 = int(now * 1000)
            tr = prep_trades(self._trades(ccy, t1 - LOOK_MIN * 60000, t1))
            close = self.closes_fn(ccy)
            s = signal(tr, close, pd.Timestamp(t1, unit="ms", tz="UTC"))
        except Exception as e:  # feed down: no adjustment
            print(f"ivsig {ccy}: {type(e).__name__}: {str(e)[:120]}", flush=True)
        self.cache[ccy] = (now, s)
        if s is not None:
            h = time.strftime("%Y-%m-%dT%H", time.gmtime(now))
            d = self.hist.setdefault(ccy, {})
            if h not in d:
                d[h] = s
                cut = time.strftime("%Y-%m-%dT%H", time.gmtime(now - (MU_DAYS + 1) * 86400))
                self.hist[ccy] = {k: v for k, v in d.items() if k >= cut}
                try:
                    self.hist_path.write_text(json.dumps(self.hist))
                except Exception:
                    pass
        return s

    def mu(self, ccy):
        now = time.time()
        cut = time.strftime("%Y-%m-%dT%H", time.gmtime(now - MU_DAYS * 86400))
        v = [x for k, x in self.hist.get(ccy, {}).items() if k >= cut]
        return float(np.mean(v)) if len(v) >= 24 else None

    def __call__(self, asset, start):
        src = "ETH" if asset == "ETH" else "BTC"
        s = self._s(src)
        return None if s is None else (s, self.mu(src))


class SkewTable:
    """Replay lookup: rrz (standardized risk reversal) of the source coin at the last hour <= start (within 3 h)."""

    def __init__(self, path):
        self.t = pd.read_parquet(path)
        if "T" in self.t.columns:
            self.t = self.t.set_index("T")
        self.t.index = pd.DatetimeIndex(self.t.index)

    def __call__(self, asset, start):
        src = "ETH" if asset == "ETH" else "BTC"
        T = pd.Timestamp(start)
        T = T.tz_localize("UTC") if T.tzinfo is None else T
        i = self.t.index.searchsorted(T - pd.Timedelta(minutes=5), "right") - 1
        if i < 0 or (T - self.t.index[i]) > pd.Timedelta(hours=3):
            return None
        v = self.t.iloc[i].get(f"rrz_{src}")
        return float(v) if v is not None and np.isfinite(v) else None


class EdgarTable:
    """Replay lookup of material SEC filings: (ticker, now) -> acceptance times <= now."""

    def __init__(self, path):
        t = pd.read_parquet(path)
        t = t[t["material"]]
        self.by = {k: sorted(pd.to_datetime(g["accept"], utc=True)) for k, g in t.groupby("ticker")}

    def __call__(self, ticker, now):
        now = pd.Timestamp(now)
        now = now.tz_localize("UTC") if now.tzinfo is None else now
        return [x for x in self.by.get(ticker, []) if x <= now]
