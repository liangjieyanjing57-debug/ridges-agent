"""Drop-in replacement for synth/miner/simulations.py:generate_simulations, using our model.

Keeps a per-asset cache of 1-minute closes (Binance spot for BTC/ETH/SOL/XRP, Hyperliquid for the
rest, as the validator routes them), tops it up with only the newest candles on every call, and
feeds the last CONTEXT_DAYS to modeling.simulate().
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from synth.utils.helpers import convert_prices_to_time_format

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("our_modeling", os.environ.get("OUR_MODELING", HERE / "modeling.py"))
model = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(model)

BINANCE = os.environ.get("BINANCE_API_HOST", "https://data-api.binance.vision") + "/api/v3/klines"
HL = "https://api.hyperliquid.xyz/info"
BINANCE_MAP = {"BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT", "XRP": "XRPUSDT"}
HL_MAP = {"HYPE": "@107", "XAU": "xyz:GOLD", "NVDAX": "xyz:NVDA", "TSLAX": "xyz:TSLA", "AAPLX": "xyz:AAPL",
          "GOOGLX": "xyz:GOOGL", "SP500": "xyz:SP500", "SPCX": "xyz:SPCX", "WTIOIL": "xyz:CL"}
CACHE_DIR = Path(os.environ.get("SYNTH_CACHE", Path.home() / ".synth_cache"))
CACHE_DIR.mkdir(parents=True, exist_ok=True)
_locks: dict[str, threading.Lock] = {}


def _fetch_binance(sym, start_ms, end_ms):
    out = []
    while start_ms < end_ms:
        r = requests.get(BINANCE, params={"symbol": sym, "interval": "1m", "startTime": start_ms, "endTime": end_ms, "limit": 1000}, timeout=20)
        r.raise_for_status()
        rows = r.json()
        if not rows:
            break
        out += [(int(x[0]), float(x[4])) for x in rows]
        start_ms = int(rows[-1][0]) + 60_000
        if len(rows) < 1000:
            break
    return out


def _fetch_hl(coin, start_ms, end_ms):
    out = []
    while start_ms < end_ms:
        r = requests.post(HL, json={"type": "candleSnapshot", "req": {"coin": coin, "interval": "1m", "startTime": start_ms, "endTime": end_ms}}, timeout=20)
        r.raise_for_status()
        rows = r.json()
        if not rows:
            break
        out += [(int(x["t"]), float(x["c"])) for x in rows]
        nxt = int(rows[-1]["t"]) + 60_000
        if nxt <= start_ms or len(rows) < 500:
            break
        start_ms = nxt
    return out


PX1M_URL = "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/bx_pot_credit/px1m.parquet"
_px1m = {"df": None, "tried": 0.0}


def _px1m_history(asset):
    """Older Hyperliquid 1-minute closes from the SN50 scorer's public file (Hyperliquid serves only 5000 candles)."""
    if _px1m["df"] is None and time.time() - _px1m["tried"] > 3600:
        _px1m["tried"] = time.time()
        try:
            import io
            r = requests.get(PX1M_URL, timeout=60)
            r.raise_for_status()
            _px1m["df"] = pd.read_parquet(io.BytesIO(r.content))
        except Exception as e:
            print(f"px1m backfill unavailable: {e!r}"[:200], flush=True)
    df = _px1m["df"]
    if df is None:
        return pd.Series(dtype=float)
    g = df[df["asset"] == asset]
    ts = g["minute_ts"].astype("int64")
    ts = ts // 1000 if len(ts) and ts.median() > 1e11 else ts
    return pd.Series(g["close"].astype(float).to_numpy(), index=pd.to_datetime(ts.to_numpy(), unit="s", utc=True)).sort_index()


def closes(asset: str, days: int) -> pd.Series:
    lock = _locks.setdefault(asset, threading.Lock())
    with lock:
        f = CACHE_DIR / f"{asset}.pkl"
        s = pd.read_pickle(f) if f.exists() else pd.Series(dtype=float)
        now_ms = int(time.time() // 60 * 60_000)
        want_from = now_ms - days * 86_400_000
        start = max(want_from, int(s.index[-1].value // 1_000_000) + 60_000) if len(s) else want_from
        rows = _fetch_binance(BINANCE_MAP[asset], start, now_ms) if asset in BINANCE_MAP else _fetch_hl(HL_MAP[asset], start, now_ms)
        if rows:
            new = pd.Series({pd.Timestamp(t, unit="ms", tz="UTC"): c for t, c in rows})
            s = pd.concat([s, new])
            s = s[~s.index.duplicated(keep="last")].sort_index()
        w0 = pd.Timestamp(want_from, unit="ms", tz="UTC")
        if asset not in BINANCE_MAP and len(s) and s.index[0] > w0 + pd.Timedelta(days=2):
            h = _px1m_history(asset)
            h = h[(h.index >= w0) & (h.index < s.index[0])]
            if len(h) > 1000:
                h = h * (float(s.iloc[0]) / float(h.iloc[-1]))  # level-match at the junction (no fake jump)
                s = pd.concat([h, s]).sort_index()
                s = s[~s.index.duplicated(keep="last")]
        s = s[s.index >= w0]
        s.to_pickle(f)
        return s


def _fetch_binance_bars(sym, start_ms, end_ms):
    out = []
    while start_ms < end_ms:
        r = requests.get(BINANCE, params={"symbol": sym, "interval": "1m", "startTime": start_ms, "endTime": end_ms, "limit": 1000}, timeout=20)
        r.raise_for_status()
        rows = r.json()
        if not rows:
            break
        out += [(int(x[0]), float(x[2]), float(x[3]), float(x[4]), float(x[5]), int(x[8])) for x in rows]
        start_ms = int(rows[-1][0]) + 60_000
        if len(rows) < 1000:
            break
    return out


def bars(asset: str, days: int) -> pd.DataFrame:
    """1-minute high/low/close/volume/trades for the Binance assets (cached like closes())."""
    lock = _locks.setdefault(asset + "_bars", threading.Lock())
    with lock:
        f = CACHE_DIR / f"{asset}_bars.pkl"
        d = pd.read_pickle(f) if f.exists() else pd.DataFrame(columns=["high", "low", "close", "volume", "trades"])
        now_ms = int(time.time() // 60 * 60_000)
        want_from = now_ms - days * 86_400_000
        start = max(want_from, int(d.index[-1].value // 1_000_000) + 60_000) if len(d) else want_from
        rows = _fetch_binance_bars(BINANCE_MAP[asset], start, now_ms)
        if rows:
            new = pd.DataFrame(rows, columns=["t", "high", "low", "close", "volume", "trades"])
            new.index = pd.to_datetime(new.pop("t"), unit="ms", utc=True)
            d = pd.concat([d, new])
            d = d[~d.index.duplicated(keep="last")].sort_index()
        d = d[d.index >= pd.Timestamp(want_from, unit="ms", tz="UTC")].astype(float)
        d.to_pickle(f)
        return d


_iv_ready = False


def _iv_setup():
    """Attach the live implied-vol signal (ivsig.LiveGap) when modeling.IV_ADJ_24H is on. Never raises."""
    global _iv_ready
    if _iv_ready or getattr(model, "IV_GAP", None) is not None or not (
            getattr(model, "IV_ADJ_24H", None) or getattr(model, "IV_ADJ_1H", None)):
        return
    _iv_ready = True
    try:
        sp = importlib.util.spec_from_file_location("our_ivsig", HERE / "ivsig.py")
        iv = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(iv)
        # same days as the 24h context: closes() trims its cache to the days asked for
        model.IV_GAP = iv.LiveGap(lambda ccy: closes(ccy, int(getattr(model, "CONTEXT_DAYS", 30))),
                                  seed_path=HERE / "iv_hist_seed.json")
    except Exception as e:
        print(f"ivsig setup failed: {type(e).__name__}: {e}", flush=True)


_nf_mod = None


def _nf_paths(asset, start_time, time_increment, time_length):
    """New model (synth/miner/nf, 2026-12-22). Any problem raises and the caller falls back to the previous model."""
    global _nf_mod
    if _nf_mod is None:
        sp = importlib.util.spec_from_file_location("nf_live", HERE / "nf" / "live.py")
        m = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(m)
        _nf_mod = m
    T = int(pd.Timestamp(start_time).timestamp())
    px, sc = _nf_mod.forecast(asset, T, time_length)
    if px.shape != (1000, time_length // time_increment + 1) or not np.isfinite(px).all() or (px <= 0).any():
        raise ValueError(f"bad paths {px.shape}")
    with open(CACHE_DIR / "nf_scales.csv", "a") as f:
        f.write(f"{int(time.time())},{asset},{T},{time_length}," + ",".join(f"{h}:{v[0]:.4f}" for h, v in sorted(sc.items())) + "\n")
    return px


_nf3_mod = None


def _nf3_paths(asset, start_time, time_increment, time_length):
    """Version 3 (synth/miner/nf3, 2026-12-23). Any problem raises; the caller then tries version 2, then the oldest model."""
    global _nf3_mod
    if _nf3_mod is None:
        import sys
        d = HERE / "nf3"
        sp = importlib.util.spec_from_file_location("nf3", d / "__init__.py", submodule_search_locations=[str(d)])
        m = importlib.util.module_from_spec(sp)
        sys.modules["nf3"] = m
        sp.loader.exec_module(m)
        _nf3_mod = importlib.import_module("nf3.live")
    T = int(pd.Timestamp(start_time).timestamp())
    px, sc = _nf3_mod.forecast(asset, T, time_length)
    if px.shape != (1000, time_length // time_increment + 1) or not np.isfinite(px).all() or (px <= 0).any():
        raise ValueError(f"bad paths {px.shape}")
    with open(CACHE_DIR / "nf3_scales.csv", "a") as f:
        f.write(f"{int(time.time())},{asset},{T},{time_length}," + ",".join(f"{h}:{v[0]:.4f}" for h, v in sorted(sc.items())) + "\n")
    return px


def generate_simulations(asset="BTC", start_time: str = "", time_increment=300, time_length=86400, num_simulations=1):
    if start_time == "":
        raise ValueError("Start time must be provided.")
    if num_simulations == 1000 and (time_length, time_increment) in ((86400, 300), (3600, 60)) and os.environ.get("NF_OFF") != "1":
        for tag, fn, nxt in (("NF3", _nf3_paths, "version 2"), ("NF", _nf_paths, "previous model")):
            if tag == "NF3" and not (HERE / "nf3" / "live.py").exists():
                continue
            try:
                return convert_prices_to_time_format(fn(asset, start_time, time_increment, time_length).tolist(), start_time, time_increment)
            except Exception as e:
                print(f"{tag}_FAIL {asset} {time_length}: {e!r}"[:300] + f" -> {nxt}", flush=True)
    if time_length in (86400, 3600):
        _iv_setup()
    days = int(getattr(model, "CONTEXT_DAYS", 10))
    if asset in BINANCE_MAP and getattr(model, "FEAT_SHORT", {}).get(time_length):
        ctx = bars(asset, days)
        ctx = ctx[ctx.index < pd.Timestamp.now(tz="UTC").floor("min")]
    else:
        ctx = closes(asset, days)
        # drop the still-open minute: only closed bars, like the backtest context
        ctx = ctx[ctx.index < pd.Timestamp.now(tz="UTC").floor("min")].to_frame("close")
    out = model.simulate(asset, start_time, time_increment, time_length, num_simulations, ctx)
    paths = np.asarray(out[2:], dtype=float)
    return convert_prices_to_time_format(paths.tolist(), start_time, time_increment)
