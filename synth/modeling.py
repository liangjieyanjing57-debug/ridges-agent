"""SN50 candidate model: filtered historical simulation.

- 1-minute log returns from the context, de-seasonalised by hour-of-day volatility.
- Current volatility: EWMA of de-seasonalised squared returns, mean-reverting to the context
  level over the horizon.
- Shocks: bootstrapped standardised residuals (keeps the fat tails), one random volatility
  multiplier per path (spread of realised volatility, which the 1h vol-CRPS term scores).
- Zero drift. Paths simulated at 1 minute and sampled at time_increment.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

CONTEXT_DAYS = 30
# time_length -> True: remove the mean of the bootstrapped standardised residuals, so the simulation really has the
# zero drift the docstring promises. Without it, a trending 30-day context leaks into the paths as drift
# (live 24h rows 2026-12-17..19: mean forecast z +0.23 at 24 h vs about 0 for the field and the leaders).
# Off by default (research flag) until the OOS check.
DEMEAN_RESID = {}
# Research flags (off by default). GLOBAL_SCALE: time_length -> multiplier on every shock (whole distribution width).
# TAIL_MIX: time_length -> (w, k): a share w of paths gets k times the volatility (fat tails without widening the
# core). Motivated by the 2026-12-21 study of the young top earners: BX credit pays asymmetrically (small losses in
# quiet blocks, very large credit in the few blocks with big moves where the field has little mass).
GLOBAL_SCALE = {}
TAIL_MIX = {}

# 1h settings chosen on the SN50 BX backtest vs the field (synth/bx_backtest.py, 2026-12-13..17 public data):
# mean excess log score vs the field median -0.0238 (old) -> -0.0003 (rank ~51 of 223 keys).
HALFLIFE_MIN = {3600: 90.0, 86400: 240.0}
REVERT_TAU_MIN = {3600: 1440.0, 86400: 4320.0}
PATH_VOL_SD = {3600: 0.2, 86400: 0.2}
MINUTE_SEASON = {3600: True, 86400: True}  # minute-of-hour volatility profile on top of hour-of-day
DOW_SEASON = {86400: True}     # time_length -> True: separate hour-of-day profiles for weekdays and weekends (UTC)
TWO_SPEED = {3600: (10.0, 20.0, 240.0)}
# time_length -> True: when the context has 1-minute high/low/volume/trades (Binance), the short-term variance of the
# two-speed model comes from an in-context regression of the next 15 minutes' variance on the last 15 minutes'
# range (Parkinson), close-to-close variance and trade count (synth/feature_check.py: range and trade count carry
# more information about the scored moves than closes alone). Official replay on 16 1h blocks (2026-12-06..18):
# total credit +2.32 with it vs +0.24 without; 1st of 209 on the 2026-12-18 00:00Z block.
# 2026-12-21 out-of-sample check (1h blocks 2026-12-18T12..19T12): with these features -0.49 (ranks 176-208), without
# -0.01 (ranks 86-163). Off.
FEAT_SHORT = {3600: False}
HSCALE = {3600: [(0, 1.05), (5, 1.05), (15, 0.9), (30, 0.9), (60, 0.95), (70, 0.95)],  # dispersion scale by horizon
          86400: [(0, 0.9), (5, 0.9), (30, 1.0), (180, 0.9), (1440, 0.9), (1460, 0.9)]}
EQ_24H = {"XAU", "SP500", "NVDAX", "GOOGLX", "TSLAX", "AAPLX", "WTIOIL", "SPCX"}
# 24h crypto (BTC ETH SOL XRP HYPE) back on the original 24h settings (no weekday/weekend or minute profile, path vol
# 0.45, no horizon scale). Official replay, 13 blocks 2026-12-12..18: original -0.09 in total, the tuned settings -5.45
# (last of 189 on the 2026-12-16 12:00Z block with -7.84; tuned won 7 of 13 blocks but lost big on Dec 16-17).
CRYPTO_24H_ORIGINAL = True
# Share of the 24h crypto paths drawn from the tuned settings (the rest from the original ones); 0 = original only.
BLEND_24H_CRYPTO = 0.0
# Short-dated implied-vol adjustment of the 24h crypto variance (see ivsig.py). IV_GAP(asset, start) -> (S, mu) or
# None; IV_ADJ_24H: {"k": [(minute, weight)...], "K": overall weight, "mu": "roll" or a number, "alt": weight for
# SOL/XRP/HYPE (they use BTC's S), "clip": max |S - mu|}. Off when either is None.
# Official replay, 31 blocks 2026-12-03..18 (24h crypto pot), against the original settings: +1.27 nats in total,
# better in 11 blocks, worse in 8, worst block -0.03 (narrowing alone +0.27; implied vol alone at K=1.0 +0.85).
IV_GAP = None       # set by live_sim (Deribit, live) or replay_drive (research table)
IV_PROFILE = [(0, 0.3), (5, 0.3), (30, 0.6), (180, 0.85), (1440, 1.0), (1460, 1.0)]
IV_ADJ_24H = {"k": IV_PROFILE, "K": 1.0, "mu": "roll", "alt": 0.8, "clip": 1.0, "clip_lo": 0.4}
HSCALE_C24 = [(0, 1.0), (30, 1.0), (180, 0.9), (1460, 0.9)]   # dispersion scale by horizon, original 24h crypto
# Same signal for the 1h crypto forecasts, flat weight over horizons: 0.6 on weekdays, 0.3 on Saturday/Sunday (weekend
# S is high by construction: quiet realized vol, options pricing Monday). Official replay, 29 blocks 2026-12-04..18
# (1h pot), against the 1h model without the signal: +5.84 nats, better in 14 blocks, worse in 8, worst block -0.18;
# flat 0.3: +1.79 (worst -0.13); flat 0.6: +4.96 (worst -0.70). Most of the gain is 2026-12-15..17.
# Skew of the 24h crypto forecasts (research; off). SKEW_GAP(asset, start) -> rrz, the Deribit 25-delta-ish risk
# reversal (put wing IV - call wing IV) standardized against its last 5 days; SKEW_24H: {"const": skewness added
# everywhere, "K": skewness per unit of -rrz, "cap": max |skewness|, "k": [(minute, weight)...]}.
SKEW_GAP = None
SKEW_24H = None
# 2026-12-21 out-of-sample check (blocks 2026-12-18T12..19T12, after the design data): no signal -0.49 in total,
# weight 0.3 -1.18, weekday 0.6 / weekend 0.3 -2.40 (ranks 199-208 of ~205). Off again.
IV_ADJ_1H = None
HSCALE_EQ_24H = [(0, 0.9), (5, 0.9), (30, 1.0), (1460, 1.0)]
# Equity-type assets barely move on weekends (UTC Sat/Sun): narrower by the share of the horizon that is weekend.
# synth/bx_eq3.py (2026-12-11..17): 24h_eq weekend rows -0.103 -> +0.017, all rows -0.033 -> +0.004 (rank ~109 -> ~39 of 202).
HSCALE_EQ_24H_WEEKEND = [(0, 0.8), (5, 0.8), (30, 0.8), (180, 0.6), (1460, 0.6)]
# 24h settings from synth/bx_backtest24.py (2026-12-13..17): 24h_crypto excess -0.0039 -> +0.0142 (rank ~45 -> ~2 of 212),
# 24h_eq -0.0746 -> about -0.002 (rank ~135 -> ~50 of 199); the weekday/weekend season is most of the eq gain.


# US market holidays behave like weekends for the equity-type assets (synth/holiday_check.py on public px1m:
# Thanksgiving 2026-11-26 1-minute variance 0.09-0.43 of a normal weekday for AAPL/GOOGL/NVDA/SP500/SPCX/TSLA,
# weekends 0.06-0.25). Christmas and New Year's Day are full closures (CME too); early closes from 18:00 UTC.
CLOSED_DAYS = ("2026-11-26", "2026-12-25", "2027-01-01")
EARLY_CLOSE_UTC = {"2026-11-27": 18, "2026-12-24": 18}
_EPOCH = pd.Timestamp("1970-01-01", tz="UTC")


def _dayno(d):
    return int((pd.Timestamp(d, tz="UTC") - _EPOCH) // pd.Timedelta(days=1))


_CLOSED_NO = np.array([_dayno(d) for d in CLOSED_DAYS])
_EARLY_NO = {_dayno(d): h for d, h in EARLY_CLOSE_UTC.items()}


def _closed(dti, asset):
    """True where the market behind the asset is shut: UTC Sat/Sun, plus US holidays for the equity-type assets."""
    dti = pd.DatetimeIndex(dti)
    m = np.asarray(dti.dayofweek) >= 5
    if asset in EQ_24H:
        days = np.asarray((dti - _EPOCH) // pd.Timedelta(days=1))
        m = m | np.isin(days, _CLOSED_NO)
        hrs = np.asarray(dti.hour)
        for dn, hr in _EARLY_NO.items():
            m = m | ((days == dn) & (hrs >= hr))
    return m


# Scheduled-risk calendar for the equity-type 24h assets (research; off when both factors are 1.0). Public data
# 2026-12-01..18 (synth/eq_calib.py): realised 24h moves were 1.5-2.2x the field's spread in windows holding the first
# session after a weekend, and 1.3-2.0x around NFP / CPI / quad witching. Variance factor per minute:
# EQ_REOPEN_K from 23:00 UTC before the first session after a closure to 21:00 UTC that day; EQ_EVENT_K from the
# event time to 21:00 UTC that day. Times from bls.gov / federalreserve.gov schedules (UTC).
EQ_REOPEN_K = 1.0
EQ_EVENT_K = 1.0
EQ_EVENTS_UTC = ("2026-12-04 13:30", "2026-12-09 19:00", "2026-12-10 13:30", "2026-12-18 13:30",
                 "2027-01-08 13:30", "2027-01-13 13:30", "2027-01-27 19:00", "2027-02-05 13:30",
                 "2027-02-11 13:30", "2027-03-10 12:30", "2027-03-17 18:00", "2027-03-19 13:30")


# Company disclosures (research; off at 1.0): after a material SEC filing of the company behind an equity-type asset,
# the variance of the following 24 h is multiplied by up to EDGAR_K (linearly fading to 1 over 24 h). Only filings
# accepted before the forecast is built count. EDGAR_EVENTS(ticker, now) -> acceptance timestamps (UTC).
# Material (pre-registered): 8-K with any item in EDGAR_ITEMS, or forms 10-Q / 10-K / NT 10-Q / NT 10-K.
EDGAR_K = 1.0
EDGAR_EVENTS = None
EQ_TICKER = {"NVDAX": "NVDA", "GOOGLX": "GOOGL", "AAPLX": "AAPL", "TSLAX": "TSLA"}
EDGAR_ITEMS = {"1.01", "1.02", "1.03", "2.01", "2.02", "2.03", "2.05", "2.06", "3.01", "3.03", "4.01", "4.02",
               "7.01", "8.01"}


def edgar_material(form, items):
    form = str(form).upper()
    if form in ("10-Q", "10-K", "NT 10-Q", "NT 10-K"):
        return True
    return form in ("8-K", "8-K/A") and bool(set(str(items).replace(" ", "").split(",")) & EDGAR_ITEMS)


def _eq_boost(fut, asset):
    """Per-minute variance factor for scheduled risk (see EQ_REOPEN_K / EQ_EVENT_K)."""
    f = np.ones(len(fut))
    if asset not in EQ_24H or (EQ_REOPEN_K == 1.0 and EQ_EVENT_K == 1.0 and EDGAR_K == 1.0):
        return f
    if EDGAR_K != 1.0 and EDGAR_EVENTS is not None and asset in EQ_TICKER:
        now = pd.Timestamp(pd.DatetimeIndex(fut)[0])
        try:
            evs = EDGAR_EVENTS(EQ_TICKER[asset], now) or []
        except Exception:
            evs = []
        futi = pd.DatetimeIndex(fut)
        for t0 in evs:
            t0 = pd.Timestamp(t0)
            t0 = t0.tz_localize("UTC") if t0.tzinfo is None else t0
            if t0 > now or now - t0 > pd.Timedelta(hours=24):
                continue
            age = np.asarray((futi - t0) / pd.Timedelta(hours=24), dtype=float)
            f = np.maximum(f, 1.0 + (EDGAR_K - 1.0) * np.clip(1.0 - age, 0.0, 1.0))
        if EQ_REOPEN_K == 1.0 and EQ_EVENT_K == 1.0:
            return f
    fut = pd.DatetimeIndex(fut)
    tmin = fut[0].floor("D") - pd.Timedelta(days=1)
    tmax = fut[-1].ceil("D")
    if EQ_REOPEN_K != 1.0:
        closed_days = set(_CLOSED_NO.tolist())
        dno = lambda x: int((x - _EPOCH) // pd.Timedelta(days=1))
        for day in pd.date_range(tmin, tmax, freq="D"):
            if day.dayofweek >= 5 or dno(day) in closed_days:
                continue
            prev = day - pd.Timedelta(days=1)
            if prev.dayofweek >= 5 or dno(prev) in closed_days:
                m = (fut >= day - pd.Timedelta(hours=1)) & (fut < day + pd.Timedelta(hours=21))
                f[np.asarray(m)] = np.maximum(f[np.asarray(m)], EQ_REOPEN_K)
    if EQ_EVENT_K != 1.0:
        for e in EQ_EVENTS_UTC:
            t0 = pd.Timestamp(e, tz="UTC")
            if t0 < tmin or t0 > tmax:
                continue
            m = (fut >= t0) & (fut < t0.floor("D") + pd.Timedelta(hours=21))
            f[np.asarray(m)] = np.maximum(f[np.asarray(m)], EQ_EVENT_K)
    return f


# Closed-market variance (research; off when empty): per-minute variance factor on minutes when the market behind an
# equity-type 24h asset is shut, split by Saturday / Sunday / holiday (incl. after an early close). Public data
# 2026-12-12 and 12-19 (synth/eq_spike.py): Saturday blocks were won by keys at 0.45-0.6x the field's width (+7.7 and
# +12.1 nats) while realised moves stayed inside |z| < 0.4; Sundays held reopen jumps (CME 23:00 UTC, xStock moves).
CLOSED_VAR_K = {}


def _closed_var(fut, asset):
    fut = pd.DatetimeIndex(fut)
    f = np.ones(len(fut))
    if not CLOSED_VAR_K or asset not in EQ_24H:
        return f
    cl = _closed(fut, asset)
    dow = np.asarray(fut.dayofweek)
    f[cl & (dow == 5)] = float(CLOSED_VAR_K.get("sat", 1.0))
    f[cl & (dow == 6)] = float(CLOSED_VAR_K.get("sun", 1.0))
    f[cl & (dow < 5)] = float(CLOSED_VAR_K.get("hol", CLOSED_VAR_K.get("sat", 1.0)))
    return f


# Per-condition width multipliers (research; off when empty). {pot: [{"cond": str, "h": minutes, "s": multiplier}]}
# fixed from calibration rows of 2026-12-01..12-14 (synth/calib.py, synth/COND_SCALE_v*.json). The condition is decided
# by the forecast's start time and asset only (known when forecasting), exactly as in the selection script.
COND_SCALE = {}
_COND_STOCK = {"NVDAX", "GOOGLX", "TSLAX", "AAPLX", "SPCX"}


def _cond_key(pot, asset, start):
    t = pd.Timestamp(start)
    t = t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC")
    dow, hr = t.dayofweek, t.hour
    if pot == "24h_eq":
        grp = "stock" if asset in _COND_STOCK else ("index" if asset == "SP500" else "commod")
        day = {0: "mon", 1: "tue-thu", 2: "tue-thu", 3: "tue-thu", 4: "fri", 5: "sat", 6: "sun"}[dow]
        return f"{grp}|{day}"
    we = "weekend" if dow >= 5 else "weekday"
    if pot == "24h_crypto":
        hb = "00-07" if hr < 8 else ("08-13" if hr < 14 else ("14-20" if hr < 21 else "21-23"))
        return f"{we}|{hb}"
    hb = "00-06" if hr < 7 else ("07-12" if hr < 13 else ("13-15" if hr < 16 else ("16-20" if hr < 21 else "21-23")))
    return f"{we}|{hb}"


def _cond_curve(time_length, asset, start, mm):
    pot = "1h" if time_length == 3600 else ("24h_eq" if asset in EQ_24H else "24h_crypto")
    rules = COND_SCALE.get(pot) or []
    ck = _cond_key(pot, asset, start)
    hs = [5, 15, 30, 60] if time_length == 3600 else [5, 30, 180, 1440]
    sv = [next((float(r["s"]) for r in rules if r["cond"] == ck and int(r["h"]) == h), 1.0) for h in hs]
    if all(v == 1.0 for v in sv):
        return None
    return np.interp(mm, [0] + hs, [sv[0]] + sv)


def _feature_short(ctx, idx, z, var_scale, hours, w=15):
    """Predicted mean of de-seasonalised squared 1-minute returns over the next w minutes."""
    try:
        d = ctx.reindex(idx)
        hi, lo = d["high"].to_numpy(float), d["low"].to_numpy(float)
        pk = np.log(np.maximum(hi, 1e-300) / np.maximum(lo, 1e-300)) ** 2 / (4 * np.log(2)) / var_scale
        tr = d["trades"].to_numpy(float)
        trm = np.array([np.nanmean(tr[hours == h]) if np.any(hours == h) else np.nanmean(tr) for h in range(int(hours.max()) + 1)])
        trn = tr / np.maximum(trm[hours], 1e-9)
        z2 = z ** 2
        ok = np.isfinite(pk) & np.isfinite(trn) & np.isfinite(z2)
        if ok.mean() < 0.9 or len(z2) < 3000:
            return None
        pk, trn, z2 = np.where(ok, pk, 0.0), np.where(ok, trn, 1.0), np.where(ok, z2, 1.0)
        c = lambda x: np.concatenate([[0.0], np.cumsum(x)])
        cz, cp, ct = c(z2), c(pk), c(trn)
        n = len(z2)
        t = np.arange(w, n - w, 5)                       # feature window [t-w+1, t], target (t, t+w]
        f = lambda cs, a, b: (cs[b] - cs[a]) / (b - a)
        X = np.column_stack([np.ones(len(t)), np.log(f(cp, t - w + 1, t + 1) + 1e-6), np.log(f(cz, t - w + 1, t + 1) + 1e-6),
                             np.log(f(ct, t - w + 1, t + 1) + 1e-6)])
        y = np.log(f(cz, t + 1, t + w + 1) + 1e-6)
        beta, *_ = np.linalg.lstsq(X, y, rcond=None)
        smear = float(np.mean(np.exp(y - X @ beta)))
        x0 = np.array([1.0, np.log(pk[-w:].mean() + 1e-6), np.log(z2[-w:].mean() + 1e-6), np.log(trn[-w:].mean() + 1e-6)])
        return float(np.clip(np.exp(x0 @ beta) * smear, 0.25, 6.0))
    except Exception:
        return None


def _ewma(x, hl):
    alpha = 1 - 0.5 ** (1 / hl)
    w = (1 - alpha) ** np.arange(len(x))[::-1]
    return float(np.sum(w * x) / np.sum(w))


def simulate(asset, start_time, time_increment=300, time_length=86_400, num_simulations=1000, context_prices=None,
             extra_steps=0, seed=None):
    w = BLEND_24H_CRYPTO if (time_length == 86400 and asset not in EQ_24H) else 0.0
    if not 0.0 < w < 1.0:
        return _simulate(asset, start_time, time_increment, time_length, num_simulations, context_prices,
                         extra_steps, seed)
    n_t = int(round(num_simulations * w))
    s0 = abs(hash((asset, str(start_time)))) % (2**32) if seed is None else int(seed)
    a = _simulate(asset, start_time, time_increment, time_length, num_simulations - n_t, context_prices,
                  extra_steps, s0, c24=True)
    b = _simulate(asset, start_time, time_increment, time_length, n_t, context_prices, extra_steps,
                  (s0 + 1) % (2**32), c24=False)
    return (start_time, time_increment, *a[2:], *b[2:])


def _simulate(asset, start_time, time_increment=300, time_length=86_400, num_simulations=1000, context_prices=None,
              extra_steps=0, seed=None, c24=None):
    """Paths start at the scored price P(T) (close of the candle opening at T): step t of the simulation is the
    1-minute return of the candle opening at last_context_minute + t, so the scored candles T+1..T+h are modelled
    with their own time-of-day volatility."""
    rng = np.random.default_rng(abs(hash((asset, str(start_time)))) % (2**32) if seed is None else seed)
    if c24 is None:
        c24 = CRYPTO_24H_ORIGINAL
    c24 = bool(c24) and time_length == 86400 and asset not in EQ_24H
    close = context_prices["close"] if isinstance(context_prices, pd.DataFrame) else context_prices
    close = close.ffill().dropna()
    last = float(close.iloc[-1])
    start = pd.Timestamp(start_time)
    if start.tzinfo is None:
        start = start.tz_localize("UTC")
    last_ts = pd.Timestamp(close.index[-1])
    if last_ts.tzinfo is None:
        last_ts = last_ts.tz_localize("UTC")
    d = int(np.clip((start - last_ts).total_seconds() // 60, 0, 10))
    lr = np.diff(np.log(close.to_numpy(dtype=float)))
    idx = close.index[1:]
    ok = np.isfinite(lr)
    lr, idx = lr[ok], idx[ok]
    n_out = time_length // 60 + extra_steps
    n_steps_min = n_out + d
    t = np.arange(1, n_steps_min + 1)
    if lr.size < 600:
        shocks = rng.standard_normal((num_simulations, n_steps_min)) * 5e-4
    else:
        di = pd.DatetimeIndex(idx)
        dow = bool(DOW_SEASON.get(time_length, False)) and not c24
        hours = np.asarray(di.hour) + (24 * _closed(di, asset) if dow else 0)
        mins = np.asarray(di.minute)
        sq = lr ** 2
        overall = sq.mean() + 1e-18
        nb = 48 if dow else 24
        season = np.array([sq[hours == h].mean() / overall if np.sum(hours == h) > 30 else 1.0 for h in range(nb)])
        season = np.clip(season, 0.05 if dow else 0.2, 5.0)
        base_var = overall * season[hours]
        ms = np.ones(60)
        if (MINUTE_SEASON.get(time_length, False) if isinstance(MINUTE_SEASON, dict) else MINUTE_SEASON) and not c24:
            r = sq / base_var
            ms = np.array([r[mins == m].mean() if np.any(mins == m) else 1.0 for m in range(60)])
            ms = np.clip(ms / ms.mean(), 0.3, 4.0)
        z = lr / np.sqrt(base_var * ms[mins])
        hl = HALFLIFE_MIN.get(time_length, 120.0)
        tau = REVERT_TAU_MIN.get(time_length, 360.0)
        ts = TWO_SPEED.get(time_length)
        fshort = None
        if ts and FEAT_SHORT.get(time_length) and isinstance(context_prices, pd.DataFrame) \
                and {"high", "low", "trades"}.issubset(context_prices.columns):
            fshort = _feature_short(context_prices, idx, z, base_var * ms[mins], hours)
        if ts:
            short = fshort if fshort is not None else float(np.clip(_ewma(z ** 2, ts[0]), 0.25, 6.0))
            long_ = float(np.clip(_ewma(z ** 2, ts[2]), 0.25, 6.0))
            mid = 1.0 + (long_ - 1.0) * np.exp(-t / tau)
            var_level = mid + (short - long_) * np.exp(-t / ts[1])
            var_level = np.maximum(var_level, 0.1)
        else:
            cur = float(np.clip(_ewma(z ** 2, hl), 0.25, 6.0))
            var_level = 1.0 + (cur - 1.0) * np.exp(-t / tau)
        resid = np.clip(z, -12, 12)
        if DEMEAN_RESID.get(time_length):
            resid = resid - resid.mean()
        resid = resid / (resid.std() + 1e-12)
        fut = last_ts + pd.to_timedelta(t, unit="min")
        fh = np.asarray(fut.hour) + (24 * _closed(fut, asset) if dow else 0)
        step_sig = np.sqrt(overall * season[fh] * ms[np.asarray(fut.minute)] * var_level)
        if time_length == 86400 and asset in EQ_24H:
            step_sig = step_sig * np.sqrt(_eq_boost(fut, asset))
            if CLOSED_VAR_K:
                step_sig = step_sig * np.sqrt(_closed_var(fut, asset))
        draws = resid[rng.integers(0, resid.size, size=(num_simulations, n_steps_min))]
        pv = np.exp(rng.normal(0, 0.45 if c24 else PATH_VOL_SD.get(time_length, 0.2), size=(num_simulations, 1)))
        pv = pv / np.sqrt(np.mean(pv ** 2))
        shocks = draws * step_sig[None, :] * pv
        if GLOBAL_SCALE.get(time_length):
            shocks = shocks * float(GLOBAL_SCALE[time_length])
        if TAIL_MIX.get(time_length):
            w_, k_ = TAIL_MIX[time_length]
            nt = int(round(float(w_) * num_simulations))
            if nt > 0:
                shocks[:nt] = shocks[:nt] * float(k_)
    cum = np.concatenate([np.zeros((num_simulations, 1)), np.cumsum(shocks, axis=1)], axis=1)
    cum = cum[:, d:] - cum[:, [d]]
    mm = np.arange(cum.shape[1])
    if time_length == 86400 and asset in EQ_24H:
        tt = start + pd.to_timedelta(mm, unit="min")
        we = _closed(tt, asset).astype(float)
        f = np.empty_like(we)
        f[0] = we[0]
        f[1:] = np.cumsum(we[1:]) / mm[1:]
        m_wd, s_wd = zip(*HSCALE_EQ_24H)
        m_we, s_we = zip(*HSCALE_EQ_24H_WEEKEND)
        cum = cum * (f * np.interp(mm, m_we, s_we) + (1 - f) * np.interp(mm, m_wd, s_wd))[None, :]
    elif c24 and HSCALE_C24:
        m, sc = zip(*HSCALE_C24)
        cum = cum * np.interp(mm, m, sc)[None, :]
    elif HSCALE.get(time_length) and not c24:
        m, sc = zip(*HSCALE[time_length])
        cum = cum * np.interp(mm, m, sc)[None, :]
    if COND_SCALE:
        cc = _cond_curve(time_length, asset, start, mm)
        if cc is not None:
            cum = cum * cc[None, :]
    ivcfg = IV_ADJ_24H if time_length == 86400 else (IV_ADJ_1H if time_length == 3600 else None)
    if asset not in EQ_24H and ivcfg and IV_GAP is not None:
        try:
            g = IV_GAP(asset, start)
        except Exception:
            g = None
        if g is not None:
            sv, mu = g
            base = mu if ivcfg.get("mu", "roll") == "roll" else float(ivcfg["mu"])
            if base is not None and np.isfinite(sv):
                cl = float(ivcfg.get("clip", 1.0))
                x = float(np.clip(sv - base, -float(ivcfg.get("clip_lo", cl)), cl))
                if asset not in ("BTC", "ETH"):
                    x *= float(ivcfg.get("alt", 0.8))
                km, kv = zip(*ivcfg.get("k", IV_PROFILE))
                kw = ivcfg.get("K", 1.0)
                if "K_we" in ivcfg and pd.Timestamp(start).dayofweek >= 5:   # Saturday / Sunday (UTC start)
                    kw = ivcfg["K_we"]
                kk = float(kw) * np.interp(mm, km, kv)
                cum = cum * np.exp(0.5 * kk * x)[None, :]
    skcfg = SKEW_24H if time_length == 86400 else None
    if asset not in EQ_24H and skcfg:
        gam = float(skcfg.get("const", 0.0))
        if skcfg.get("K") and SKEW_GAP is not None:
            try:
                zr = SKEW_GAP(asset, start)
            except Exception:
                zr = None
            if zr is not None and np.isfinite(zr):
                gam -= float(skcfg["K"]) * float(np.clip(zr, -3.0, 3.0))
        cap = float(skcfg.get("cap", 0.6))
        gam = float(np.clip(gam, -cap, cap))
        if gam != 0.0:   # Cornish-Fisher style monotone transform per horizon: x + g/6 * (x^2/s - s)
            km, kv = zip(*skcfg.get("k", [(0, 1.0), (1460, 1.0)]))
            lam = (gam / 6.0) * np.interp(mm, km, kv)
            mu0, sd = cum.mean(axis=0), cum.std(axis=0)
            sd = np.where(sd > 0, sd, np.nan)
            new = cum + np.nan_to_num(lam[None, :] * (cum ** 2 / sd[None, :] - sd[None, :]))
            sd1 = new.std(axis=0)   # keep each horizon's mean and spread: only the shape changes
            cum = np.where(np.isfinite(sd) & (sd1 > 0),
                           mu0[None, :] + (new - new.mean(axis=0)[None, :]) * np.nan_to_num(sd / np.where(sd1 > 0, sd1, 1.0))[None, :],
                           cum)
    k = time_increment // 60
    cum = cum[:, ::k]
    paths = last * np.exp(cum)
    return (start_time, time_increment, *paths)
