"""Log of public market data that has no public history: every 20 s the context of Hyperliquid's stock, index and commodity markets and of its
coins (oracle, mark, mid, impact prices, open interest), every minute the best levels of the order book, open interest of Binance futures as shown
by CoinGecko, every five minutes the implied volatilities of Deribit's options near the money. Research data only."""
import concurrent.futures as cf, json, os, time, urllib.request
import numpy as np, pandas as pd
os.makedirs("pub", exist_ok=True); END = time.time() + 60 * float(os.environ.get("MINUTES", "325")); H = "https://api.hyperliquid.xyz/info"
X = ["SP500", "XYZ100", "GOLD", "CL", "NVDA", "TSLA", "AAPL", "GOOGL", "SPCX", "SILVER", "MSTR", "AMZN", "META", "MSFT", "MU", "COIN"]; C = ["BTC", "ETH", "SOL", "XRP", "HYPE"]; BOOK = ["xyz:" + a for a in X[:9]] + C
M = {m: i + 1 for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}; A, B, O, V, err = [], [], [], [], {}


def js(u, d=None, t=12):
    try: return json.loads(urllib.request.urlopen(urllib.request.Request(u, data=None if d is None else json.dumps(d).encode(), headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0", "Accept": "application/json"}), timeout=t).read())
    except Exception as e: k = u[8:30] + repr(e)[:40]; err[k] = err.get(k, 0) + 1; return None


f = lambda v: float(v) if v not in (None, "") else np.nan


def ctx(dex):
    t = time.time(); r = js(H, {"type": "metaAndAssetCtxs", **({"dex": dex} if dex else {})})
    if not r: return []
    want = X if dex else C; o = []
    for u, c in zip(r[0]["universe"], r[1]):
        a = u["name"].split(":")[-1]
        if a in want: i = c.get("impactPxs") or [None, None]; o.append((int(t), a, f(c["oraclePx"]), f(c["markPx"]), f(c["midPx"]), f(i[0]), f(i[1]), f(c.get("premium")), f(c["openInterest"]), f(c["dayNtlVlm"])))
    return o


def book(c):
    t = time.time(); r = js(H, {"type": "l2Book", "coin": c})
    if not r: return []
    b, a = r["levels"]; g = lambda s, k: sum(float(x["sz"]) for x in s[:k]); return [(int(t), c.split(":")[-1], f(b[0]["px"]), f(a[0]["px"]), g(b, 1), g(a, 1), g(b, 5), g(a, 5), g(b, 20), g(a, 20), f(b[-1]["px"]), f(a[-1]["px"]))] if a and b else []


def gecko():
    t = int(time.time()); r = js("https://api.coingecko.com/api/v3/derivatives/exchanges/binance_futures?include_tickers=unexpired"); return [(t, x["symbol"], f(x["last"]), f(x.get("open_interest_usd")), int(x.get("last_traded") or 0)) for x in (r or {}).get("tickers", []) if x["symbol"] in ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "HYPEUSDT")]


def opt(c):
    t = int(time.time()); r = js(f"https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency={c}&kind=option"); o = []
    for x in (r or {}).get("result", []):
        n = x["instrument_name"].split("-"); e = pd.Timestamp(year=2000 + int(n[1][-2:]), month=M[n[1][-5:-2]], day=int(n[1][:-5]), hour=8).timestamp(); s = f(x.get("underlying_price")); k = float(n[2].replace("d", ".")); d = (e - t) / 86400; iv = f(x.get("mark_iv"))
        if 0 < d < 40 and iv > 0 and abs(np.log(k / s)) / (iv / 100 * np.sqrt(max(d, .05) / 365)) < 1.2: o.append((t, c, int(e), k, n[3] == "C", iv, s, f(x.get("open_interest")), f(x.get("volume"))))
    return o


def save():
    for n, r, c in (("ctx", A, ["at", "a", "oracle", "mark", "mid", "ibid", "iask", "premium", "oi", "vlm"]), ("book", B, ["at", "a", "bid", "ask", "bs1", "as1", "bs5", "as5", "bs20", "as20", "bfar", "afar"]), ("gecko", O, ["at", "symbol", "price", "oi_usd", "traded"]), ("opt", V, ["at", "ccy", "e", "k", "call", "iv", "s", "oi", "vol"])): pd.DataFrame(r, columns=c).to_parquet(f"pub/{n}.parquet", index=False, compression="zstd")


ex = cf.ThreadPoolExecutor(8); n = 0; last = time.time()
while time.time() < END:
    t0 = time.time() // 20 * 20; J = [(A, ex.submit(ctx, "xyz")), (A, ex.submit(ctx, ""))]
    if n % 3 == 0: J += [(B, ex.submit(book, c)) for c in BOOK] + [(O, ex.submit(gecko))]
    if n % 15 == 0: J += [(V, ex.submit(opt, c)) for c in ("BTC", "ETH")]
    for L, q in J: L += q.result()
    n += 1
    if n in (1, 4) or n % 90 == 0: print(time.strftime("%m-%d %H:%M:%S"), "rows", len(A), len(B), len(O), len(V), "errors", err, flush=True); save()
    time.sleep(max(0, t0 + 20 - time.time()))
save(); print("done", n, err)
