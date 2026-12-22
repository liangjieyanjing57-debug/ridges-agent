"""Live inputs for engine.forecast. Data: Binance spot 1-minute bars (crypto), Hyperliquid 1-minute closes with the scorer's
public px1m as older history (stocks, gold, oil), Deribit DVOL (24h crypto). Everything is cached on disk and topped up.
All times are unix seconds; `now` can be injected for tests."""
import io, json, os, sys, threading, time, urllib.request
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine as G
from engine import L, E
API = os.environ.get("BINANCE_API_HOST", "https://data-api.binance.vision") + "/api/v3/klines"
HL, S3 = "https://api.hyperliquid.xyz/info", "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"
HLC = {"XAU": "xyz:GOLD", "NVDAX": "xyz:NVDA", "TSLAX": "xyz:TSLA", "AAPLX": "xyz:AAPL", "GOOGLX": "xyz:GOOGL", "SP500": "xyz:SP500", "SPCX": "xyz:SPCX", "WTIOIL": "xyz:CL"}
DIR = Path(os.environ.get("NF_CACHE", Path.home() / ".synth_nf")); DIR.mkdir(parents=True, exist_ok=True)
BC = ["t", "high", "low", "close", "volume", "trades", "tbv"]; DAYS_B, DAYS_H, PAD = 60, 45, 1450
_lock = threading.RLock(); _mem, _px, _dv = {}, {}, {}


def _get(u, data=None, tries=3):
    for i in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(u, data=data, headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"}), timeout=15).read()
        except Exception as e:
            err = e; time.sleep(.5 + i)
    raise err


def _binance(a, s, e):
    """closed bars opening in [s, e]"""
    out = []
    while s <= e:
        k = json.loads(_get(f"{API}?symbol={a}USDT&interval=1m&startTime={s*1000}&endTime={e*1000+59999}&limit=1000"))
        if not k: break
        out += [(r[0] // 1000, float(r[2]), float(r[3]), float(r[4]), float(r[5]), float(r[8]), float(r[9])) for r in k if r[0] // 1000 <= e]; s = k[-1][0] // 1000 + 60
        if len(k) < 1000: break
    return pd.DataFrame(out, columns=BC)


def _hl(a, s, e):
    out = []
    while s <= e:
        k = json.loads(_get(HL, json.dumps({"type": "candleSnapshot", "req": {"coin": HLC[a], "interval": "1m", "startTime": s * 1000, "endTime": e * 1000 + 59999}}).encode()))
        if not k: break
        out += [(int(r["t"]) // 1000, float(r["c"])) for r in k if int(r["t"]) // 1000 <= e]; n = int(k[-1]["t"]) // 1000 + 60
        if n <= s or len(k) < 500: break
        s = n
    return pd.DataFrame(out, columns=["t", "close"])


def _px1m(a):
    if "d" not in _px or time.time() - _px["at"] > 6 * 3600:
        d = pd.read_parquet(io.BytesIO(_get(S3 + "bx_pot_credit/px1m.parquet"))); m = d["minute_ts"].astype("int64").to_numpy(); d["t"] = np.where(m > 1e11, m // 1000, m); _px.update(d=d[["asset", "t", "close"]], at=time.time())
    q = _px["d"]; return q[q["asset"] == a][["t", "close"]].astype({"close": float})


def raw(a, last_open):
    """cached bars up to the candle opening at last_open (which must have closed)"""
    eq = a in HLC; f = DIR / f"{a}.parquet"; days = DAYS_H if eq else DAYS_B; lo = last_open - days * 86400
    d = _mem.get(a)
    if d is None: d = pd.read_parquet(f) if f.exists() else pd.DataFrame(columns=["t", "close"] if eq else BC)
    s = max(lo, int(d["t"].iloc[-1]) + 60) if len(d) else lo
    if s <= last_open:
        n = _hl(a, max(s, last_open - 4990 * 60), last_open) if eq else _binance(a, s, last_open)
        if eq and len(n) and (not len(d) or int(n["t"].iloc[0]) > s + 60):               # older part from the scorer's file, same price level
            q = _px1m(a); q = q[(q["t"] >= s) & (q["t"] < int(n["t"].iloc[0]))]; d = pd.concat([d, q], ignore_index=True)
        d = pd.concat([d, n], ignore_index=True).drop_duplicates("t", keep="last").sort_values("t"); d = d[d["t"] >= lo].reset_index(drop=True); big = len(n) > 200 or last_open % 1800 == 0; _mem[a] = d
        if big: d.to_parquet(f, index=False)
    return d[d["t"] <= last_open]


def bars(a, last_open):
    d = raw(a, last_open); eq = a in HLC
    if not len(d) or int(d["t"].iloc[-1]) < last_open - (1200 if eq else 60): raise RuntimeError(f"{a}: newest bar {int(d['t'].iloc[-1]) if len(d) else None}, wanted {last_open}")
    g = np.arange(int(d["t"].iloc[0]), last_open + 60 * (PAD + 1), 60); x = d.set_index("t").reindex(g); na = x["close"].isna(); x["close"] = x["close"].ffill()
    for c in ("high", "low"): x[c] = x["close"] if eq else x[c].where(~na, x["close"])
    for c in ("volume", "trades", "tbv"): x[c] = 0.0 if eq else x[c].fillna(0)
    return L.Bars(x.reset_index(names="t"))


def dvol(T):
    if "d" not in _dv or T - _dv["at"] > 1500:
        out = {}
        for c in ("BTC", "ETH"):
            j = json.loads(_get(f"https://www.deribit.com/api/v2/public/get_volatility_index_data?currency={c}&start_timestamp={(T-90*3600)*1000}&end_timestamp={T*1000}&resolution=3600"))
            r = sorted((int(q[0]) // 1000, float(q[4])) for q in j["result"]["data"]); out[c] = (np.array([q[0] for q in r]), np.array([q[1] for q in r]))
        _dv.update(d=out, at=T)
    return _dv["d"]


def forecast(asset, T, tl, root=None):
    """prices (1000, steps+1) and the scales used"""
    pot = "1h" if tl == 3600 else ("24h_eq" if asset in HLC else "24h_crypto"); lo = T - 60 * G.LAST
    with _lock:
        b = bars(asset, lo); btc = None if asset in HLC or asset == "BTC" else bars("BTC", lo); p = E.Profile(b) if asset in HLC else None; dv = None
        if pot == "24h_crypto":
            try: dv = dvol(T)
            except Exception as e: print(f"dvol unavailable: {e!r}"[:200], flush=True)
        p0 = float(np.exp(b.lc[b.idx(T) - G.LAST])); return G.forecast(pot, asset, T, p0, b, p, btc, dv, root)
