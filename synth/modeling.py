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

HALFLIFE_MIN = {3600: 45.0, 86400: 240.0}
REVERT_TAU_MIN = {3600: 1440.0, 86400: 4320.0}
PATH_VOL_SD = {3600: 0.45, 86400: 0.45}


def simulate(asset, start_time, time_increment=300, time_length=86_400, num_simulations=1000, context_prices=None,
             extra_steps=0, seed=None):
    rng = np.random.default_rng(abs(hash((asset, str(start_time)))) % (2**32) if seed is None else seed)
    close = context_prices["close"] if isinstance(context_prices, pd.DataFrame) else context_prices
    close = close.ffill().dropna()
    last = float(close.iloc[-1])
    lr = np.diff(np.log(close.to_numpy(dtype=float)))
    idx = close.index[1:]
    ok = np.isfinite(lr)
    lr, idx = lr[ok], idx[ok]
    n_steps_min = time_length // 60 + extra_steps
    if lr.size < 600:
        sig = 5e-4
        shocks = rng.standard_normal((num_simulations, n_steps_min)) * sig
    else:
        hours = np.asarray(pd.DatetimeIndex(idx).hour)
        sq = lr ** 2
        overall = sq.mean() + 1e-18
        season = np.array([sq[hours == h].mean() / overall if np.any(hours == h) else 1.0 for h in range(24)])
        season = np.clip(season, 0.2, 5.0)
        z = lr / np.sqrt(overall * season[hours])
        # EWMA level of de-seasonalised variance (in units of `overall`)
        hl = HALFLIFE_MIN.get(time_length, 120.0)
        alpha = 1 - 0.5 ** (1 / hl)
        w = (1 - alpha) ** np.arange(len(z))[::-1]
        cur = float(np.sum(w * z ** 2) / np.sum(w))
        cur = float(np.clip(cur, 0.25, 6.0))
        # standardised residuals for bootstrap (winsorised a little)
        resid = np.clip(z, -12, 12)
        resid = resid / (resid.std() + 1e-12)
        tau = REVERT_TAU_MIN.get(time_length, 360.0)
        t = np.arange(1, n_steps_min + 1)
        var_level = 1.0 + (cur - 1.0) * np.exp(-t / tau)
        start = pd.Timestamp(start_time)
        fut_hours = ((start.hour * 60 + start.minute + t) // 60) % 24
        step_sig = np.sqrt(overall * season[fut_hours] * var_level)
        draws = resid[rng.integers(0, resid.size, size=(num_simulations, n_steps_min))]
        pv = np.exp(rng.normal(0, PATH_VOL_SD.get(time_length, 0.2), size=(num_simulations, 1)))
        pv = pv / np.sqrt(np.mean(pv ** 2))
        shocks = draws * step_sig[None, :] * pv
    cum = np.concatenate([np.zeros((num_simulations, 1)), np.cumsum(shocks, axis=1)], axis=1)
    k = time_increment // 60
    cum = cum[:, ::k]
    paths = last * np.exp(cum)
    return (start_time, time_increment, *paths)
