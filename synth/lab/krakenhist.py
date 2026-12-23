"""Public Kraken Futures analytics (open interest, liquidations, spreads, liquidity, trade counts ...) in five-minute steps, long history. Research data only."""
import concurrent.futures as cf, json, os, sys, time, urllib.request, urllib.error
import numpy as np, pandas as pd
S = os.environ["SYM"]; A = int(pd.Timestamp(os.environ.get("FROM", "2023-01-01"), tz="UTC").timestamp()); now = int(time.time()) // 300 * 300; os.makedirs("pub", exist_ok=True); t0 = time.time(); B = "https://futures.kraken.com/api/charts/v1/analytics"
TY = os.environ.get("TYPES", "open-interest,liquidation-volume,trade-count,trade-volume,spreads,liquidity,slippage,orderbook,future-basis,long-short-ratio,aggressor-differential,rolling-volatility,cvd,top-traders,long-short-info").split(",")


def get(u):
    for i in range(6):
        try: return json.loads(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=60).read())
        except urllib.error.HTTPError as e:
            if e.code in (400, 404): return dict(error=e.code, text=e.read()[:200].decode("utf8", "ignore"))
            time.sleep(2 + 3 * i)
        except Exception: time.sleep(2 + 3 * i)
    return dict(error="failed")


for ty in TY:
    j = get(f"{B}/{S}/{ty}?since={now - 7200}&interval=300"); r = j.get("result") or {}; print(ty, "now:", str(j)[:330], flush=True)
    if not r.get("timestamp"): continue
    s, T, V, n = A, [], [], 0
    while s < now and n < 2500:
        j = get(f"{B}/{S}/{ty}?since={s}&to={min(now, s + 300 * 2000)}&interval=300"); r = j.get("result") or {}; t = r.get("timestamp") or []; n += 1
        if not t: s += 300 * 2000; continue
        d = r["data"]; T.append(np.array(t, "int64"))
        if isinstance(d, dict): V.append(pd.json_normalize({k: v for k, v in d.items()} if not any(isinstance(v, dict) for v in d.values()) else [{}]) if False else {k: v for k, v in d.items()})
        else: V.append(d)
        s = max(int(t[-1]) + 300, s + 300)
        if n % 60 == 0: print("  ", ty, pd.Timestamp(s, unit="s"), n, f"{time.time()-t0:.0f}s", flush=True)
    if not T: continue
    def flat(d, m):
        o = {}
        if isinstance(d, dict):
            for k, v in d.items():
                if isinstance(v, dict): o.update({f"{k}.{a}": b for a, b in flat(v, m).items()})
                elif isinstance(v, list) and len(v) == m: o.update({(k if a == "v" else f"{k}.{a}"): b for a, b in flat(v, m).items()})
            return o
        if len(d) and isinstance(d[0], (list, tuple)): return {str(i): [x[i] if i < len(x) else None for x in d] for i in range(len(d[0]))}
        if len(d) and isinstance(d[0], dict): return {k: [x.get(k) for x in d] for k in d[0]}
        return {"v": d}
    X = pd.concat([pd.DataFrame({"t": t, **{k: pd.to_numeric(pd.Series(v), errors="coerce").to_numpy() for k, v in flat(d, len(t)).items() if len(v) == len(t)}}) for t, d in zip(T, V)], ignore_index=True).drop_duplicates("t").sort_values("t"); X.astype({c: "float32" for c in X if c != "t"}).to_parquet(f"pub/{S}_{ty}.parquet", index=False, compression="zstd"); print("saved", ty, X.shape, X.columns.tolist(), pd.Timestamp(int(X.t.min()), unit="s"), f"{time.time()-t0:.0f}s", flush=True)
