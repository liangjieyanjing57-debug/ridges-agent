"""Live inputs for version 3. Binance spot 1-minute bars (coins), Binance spot second bars condensed to 15-second blocks (the four
large coins), Hyperliquid 1-minute closes with the scorer's public file as older history (stocks, gold, oil), Deribit DVOL (24 h
coins). Everything is cached on disk and topped up. Times are unix seconds. The minute bar that closes one minute before the start
must be there; second bars are used up to 45 seconds before the start and are optional (the model was trained to cope without)."""
import concurrent.futures as cf, io, json, os, sys, threading, time, urllib.request
from pathlib import Path
import numpy as np, pandas as pd
if __package__:
    from . import engine as G
else:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import engine as G
L, E, V3 = G.L, G.E, G.V3
API = os.environ.get("BINANCE_API_HOST", "https://data-api.binance.vision") + "/api/v3/klines"
HL, S3 = "https://api.hyperliquid.xyz/info", "https://sn50-validator-test-450480.s3.us-east-2.amazonaws.com/v1/"
HLC = {"XAU": "xyz:GOLD", "NVDAX": "xyz:NVDA", "TSLAX": "xyz:TSLA", "AAPLX": "xyz:AAPL", "GOOGLX": "xyz:GOOGL", "SP500": "xyz:SP500", "SPCX": "xyz:SPCX", "WTIOIL": "xyz:CL"}
DIR = Path(os.environ.get("NF3_CACHE", Path.home() / ".synth_nf3")); DIR.mkdir(parents=True, exist_ok=True)
BC = ["t", "high", "low", "close", "volume", "trades", "tbv"]; DAYS_B, DAYS_H, PAD = 60, 45, 1450; SEC_KEEP = 5760 + 960 + 240       # blocks kept: 29 hours
_lock = threading.RLock(); _mem, _px, _dv, _sec = {}, {}, {}, {}; _now = time.time


def _get(u, data=None, tries=3, timeout=15):
    for i in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(u, data=data, headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"}), timeout=timeout).read()
        except Exception as e:
            err = e; time.sleep(.5 + i)
    raise err


def _binance(a, s, e):
    """closed bars opening in [s, e]"""
    out = []
    while s <= e:
        k = json.loads(_get(f"{API}?symbol={a}USDT&interval=1m&startTime={s*1000}&endTime={e*1000+59999}&limit=1000", timeout=7))
        if not k: break
        out += [(r[0] // 1000, float(r[2]), float(r[3]), float(r[4]), float(r[5]), float(r[8]), float(r[9])) for r in k if r[0] // 1000 <= e]; s = k[-1][0] // 1000 + 60
        if len(k) < 1000: break
    return pd.DataFrame(out, columns=BC)


def _hl(a, s, e):
    out = []
    while s <= e:
        k = json.loads(_get(HL, json.dumps({"type": "candleSnapshot", "req": {"coin": HLC[a], "interval": "1m", "startTime": s * 1000, "endTime": e * 1000 + 59999}}).encode(), timeout=7))
        if not k: break
        out += [(int(r["t"]) // 1000, float(r["c"])) for r in k if int(r["t"]) // 1000 <= e]; n = int(k[-1]["t"]) // 1000 + 60
        if n <= s or len(k) < 500: break
        s = n
    return pd.DataFrame(out, columns=["t", "close"])


def _px1m(a):
    if "d" not in _px or time.time() - _px["at"] > 6 * 3600:
        d = pd.read_parquet(io.BytesIO(_get(S3 + "bx_pot_credit/px1m.parquet", timeout=60))); m = d["minute_ts"].astype("int64").to_numpy(); d["t"] = np.where(m > 1e11, m // 1000, m); _px.update(d=d[["asset", "t", "close"]], at=time.time())
    q = _px["d"]; return q[q["asset"] == a][["t", "close"]].astype({"close": float})


def raw(a, last_open):
    """cached bars up to the candle opening at last_open (which must have closed)"""
    eq = a in HLC; f = DIR / f"{a}.parquet"; days = DAYS_H if eq else DAYS_B; lo = last_open - days * 86400; d = _mem.get(a)
    if d is None:
        old = Path.home() / ".synth_nf" / f"{a}.parquet"; d = pd.read_parquet(f) if f.exists() else pd.read_parquet(old) if old.exists() and "NF3_CACHE" not in os.environ else pd.DataFrame(columns=["t", "close"] if eq else BC)
    s = max(lo, int(d["t"].iloc[-1]) + 60) if len(d) else lo
    if s <= last_open:
        n = _hl(a, max(s, last_open - 4990 * 60), last_open) if eq else _binance(a, s, last_open)
        if eq and len(n) and (not len(d) or int(n["t"].iloc[0]) > s + 60):               # older part from the scorer's file, same price level
            q = _px1m(a); q = q[(q["t"] >= s) & (q["t"] < int(n["t"].iloc[0]))]; d = pd.concat([d, q], ignore_index=True)
        d = pd.concat([d, n], ignore_index=True).drop_duplicates("t", keep="last").sort_values("t"); d = d[d["t"] >= lo].reset_index(drop=True); big = len(n) > 200 or last_open % 1800 == 0; _mem[a] = d
        if big: d.to_parquet(f, index=False)
    return d[d["t"] <= last_open]


def bars(a, last_open, wait=6.0):
    """bars on a full minute grid. The newest candle can take a moment to appear: ask again for up to `wait` seconds. A quiet
    Hyperliquid minute has no candle at all, so there a gap at the end is accepted after two tries."""
    eq = a in HLC; t0 = time.time()
    while True:
        d = raw(a, last_open); have = int(d["t"].iloc[-1]) if len(d) else 0
        if have >= last_open or (eq and have >= last_open - 1200 and time.time() - t0 > 1.5): break
        if time.time() - t0 > wait: raise RuntimeError(f"{a}: newest bar {have or None}, wanted {last_open}")
        time.sleep(.7)
    g = np.arange(int(d["t"].iloc[0]), last_open + 60 * (PAD + 1), 60); x = d.set_index("t").reindex(g); na = x["close"].isna(); x["close"] = x["close"].ffill()
    for c in ("high", "low"): x[c] = x["close"] if eq else x[c].where(~na, x["close"])
    for c in ("volume", "trades", "tbv"): x[c] = 0.0 if eq else x[c].fillna(0)
    return L.Bars(x.reset_index(names="t"))


def _seconds(a, s, e):
    """second bars opening in [s, e)"""
    out = []
    while s < e:
        k = json.loads(_get(f"{API}?symbol={a}USDT&interval=1s&startTime={s*1000}&endTime={min(e, s + 1000)*1000-1}&limit=1000", tries=2, timeout=6))
        out += [(r[0] // 1000, float(r[2]), float(r[3]), float(r[4]), float(r[7]), float(r[8]), float(r[10])) for r in k]; s += 1000
    return np.array(out, float).reshape(-1, 7)


_slock = {a: threading.Lock() for a in V3.MAJ}


def sec_update(a, end, budget=None):
    """15-second blocks of coin a up to `end` (multiple of 15); a long gap is filled as far as the time budget allows"""
    f = DIR / f"{a}_blocks.parquet"; d = _sec.get(a); t0 = time.time()
    if d is None: d = pd.read_parquet(f) if f.exists() else None
    lo = end - 15 * SEC_KEEP; s = max(lo, int(d["t"].iloc[-1]) + 15) if d is not None and len(d) else lo
    if d is not None and len(d) and s - int(d["t"].iloc[-1]) > 15: d = None                       # older than everything we keep
    n0 = 0
    while s < end:
        e = min(end, s + 990); q = _seconds(a, s, e); n0 += 1
        if len(q) < .5 * (e - s): raise RuntimeError(f"{a}: only {len(q)} second bars for {e - s} s")
        if q[0, 0] > s: q = np.vstack([[s, *([q[0, 3]] * 3), 0, 0, 0], q])
        if q[-1, 0] < e - 1: q = np.vstack([q, [e - 1, *([q[-1, 3]] * 3), 0, 0, 0]])
        n = V3.blocks(*q.T)
        if d is not None and len(d):                                                                  # returns across the seam
            c0 = float(d["lc"].iloc[-1]); n.loc[0, "r1"] += (np.log(q[0, 3]) - c0) ** 2
            if len(q) > 4: n.loc[0, "r5"] += (np.log(q[4, 3]) - c0) ** 2 - (np.log(q[4, 3]) - np.log(q[0, 3])) ** 2
        d = n if d is None else pd.concat([d, n], ignore_index=True); s = e; _sec[a] = d
        if budget and time.time() - t0 > budget: break
    if d is None: return d
    d = d[d["t"] >= lo].reset_index(drop=True); _sec[a] = d
    if len(d) and (end % 1800 < 15 or n0 > 20 or not f.exists()): d.to_parquet(f, index=False)
    return d


def warm(T=None):
    """fill the whole second-bar history (29 hours per coin; about 110 requests each). Used by the installer and, in the background,
    after a long pause of the service."""
    end = (int(T or _now()) - V3.CUT) // 15 * 15; out = {}
    def one(a):
        with _slock[a]: return a, sec_update(a, end)
    with cf.ThreadPoolExecutor(4) as ex:
        for q in [ex.submit(one, a) for a in V3.MAJ]:
            try: a, d = q.result(); out[a] = len(d)
            except Exception as e: print(f"second bars: {e!r}"[:200], flush=True)
    return out


_bg = {}


def micro(T, budget=5.0):
    """{coin: Micro} with blocks that end 45 seconds before T; coins whose second bars are not available are left out (the model
    copes without). Gaps of more than an hour are filled in the background instead of holding up the forecast."""
    end = (T - V3.CUT) // 15 * 15; out = {}; gap = {}
    for a in V3.MAJ:
        d = _sec.get(a); f = DIR / f"{a}_blocks.parquet"
        if d is None and f.exists(): d = _sec[a] = pd.read_parquet(f)
        gap[a] = end - (int(d["t"].iloc[-1]) + 15) if d is not None and len(d) else 10 ** 9
    if max(gap.values()) > 3600 and not (_bg.get("t") and _bg["t"].is_alive()): _bg["t"] = threading.Thread(target=warm, daemon=True); _bg["t"].start(); print("second bars: filling a long gap in the background", flush=True)
    def one(a):
        if gap[a] > 3600 or not _slock[a].acquire(timeout=1.0): return a, None
        try: return a, sec_update(a, end, budget)
        finally: _slock[a].release()
    with cf.ThreadPoolExecutor(4) as ex:
        for q in [ex.submit(one, a) for a in V3.MAJ]:
            try:
                a, d = q.result(timeout=budget + 14)
                if d is not None and len(d) and int(d["t"].iloc[-1]) + 15 >= end and end - int(d["t"].iloc[0]) >= 15 * 5760: out[a] = V3.Micro(d[d["t"] < end])
            except Exception as e: print(f"second bars: {e!r}"[:200], flush=True)
    return out


def dvol(T):
    if "d" not in _dv or T - _dv["at"] > 1500:
        out = {}
        for c in ("BTC", "ETH"):
            j = json.loads(_get(f"https://www.deribit.com/api/v2/public/get_volatility_index_data?currency={c}&start_timestamp={(T-90*3600)*1000}&end_timestamp={T*1000}&resolution=3600", timeout=6))
            r = sorted((int(q[0]) // 1000, float(q[4])) for q in j["result"]["data"]); out[c] = (np.array([q[0] for q in r]), np.array([q[1] for q in r]))
        _dv.update(d=out, at=T)
    return _dv["d"]


_mic = {}


def forecast(asset, T, tl, root=None):
    """prices (1000, steps+1) and the scales used. Call it 43 seconds before the start (coins) or 57 seconds before (others)."""
    pot = "1h" if tl == 3600 else ("24h_eq" if asset in HLC else "24h_crypto"); lo = T - 60 * G.LAST
    with _lock:
        b = bars(asset, lo); btc = None if asset in HLC or asset == "BTC" else bars("BTC", lo); p = E.Profile(b) if asset in HLC else None; dv = mc = None
        if pot == "24h_crypto":
            try: dv = dvol(T)
            except Exception as e: print(f"dvol unavailable: {e!r}"[:200], flush=True)
        if pot != "24h_eq":
            if _mic.get("T") != T: _mic.update(T=T, m=micro(T))                        # one download per round, shared by all coins
            mc = _mic["m"]
        p0 = float(np.exp(b.lc[b.idx(T) - G.LAST])); return G.forecast(pot, asset, T, p0, b, p, btc, dv, mc, root)
