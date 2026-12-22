"""Offline BX block replay with the official SN50 scoring code, optionally with our model as an extra player.

  python -I drive.py build   --vendor V --data D --work W --pot 1h --blocks 2026-12-18T00:00:00Z,...
  python -I drive.py score   --vendor V --work W --pot 1h --block 2026-12-18T00:00:00Z [--variant old|tuned --model-dir M --data D]

build: one bx.sqlite with every published key (binned counts = the scorer's ens rows), prices, px1m, dvol, rounds, regs.
score: copies the sqlite, optionally adds our forecasts (uid 999) for the stride rounds in [b0 - 4 d, b0 + 12 h),
recomputes the block with the published seed and rules, prints our credit/rank and the check against published credit.
"""
import argparse, datetime as dt, glob, json, os, shutil, sys, time
from pathlib import Path

for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS", "BLIS_NUM_THREADS"):
    os.environ[_v] = "1"
os.environ.setdefault("BX_MIX_WORKERS", "2")

ap = argparse.ArgumentParser()
ap.add_argument("cmd")
ap.add_argument("--vendor", required=True)
ap.add_argument("--data")
ap.add_argument("--work", required=True)
ap.add_argument("--pot", required=True)
ap.add_argument("--blocks")
ap.add_argument("--block")
ap.add_argument("--variant", default="none")
ap.add_argument("--model-dir")
ap.add_argument("--lookback", type=int, default=10)
a = ap.parse_args()
sys.path.insert(0, a.vendor)
sys.path.insert(0, os.path.join(a.vendor, "tools"))
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import public_replay as R
from sn50 import bx, bx_data, bx_shadow
from sn50 import bx_density as D

POT, COMP = a.pot, R.POT_COMP[a.pot]
ASSETS = R.POT_ASSETS[a.pot]


def ts(s):
    return int(R.parse_utc(s).timestamp())


if a.cmd == "build":
    work = Path(a.work); work.mkdir(parents=True, exist_ok=True)
    data = Path(a.data)
    shutil.copytree(data / "bx_pot_credit", work / "bx_pot_credit", dirs_exist_ok=True)
    (work / "prices/date=all/hour=00").mkdir(parents=True, exist_ok=True)
    shutil.copy(data / "prices_all.parquet", work / "prices/date=all/hour=00/prices.parquet")
    con = R.connect(work)
    b0s = [ts(b) for b in a.blocks.split(",")]
    t0 = min(b0s) - a.lookback * 86400
    t1 = max(b0s) + bx.BLOCK_S
    print("prices", R.load_prices_into_db(con, work), "dvol", R.write_dvol_json(work),
          "rounds", R.load_rounds_into_db(con, work, COMP, ASSETS, t0, t1), "regs", R.load_regs(con, work), flush=True)
    H = len(D.HORIZONS[COMP])
    cols = [f"h{hm}_b{b:02d}" for hm in D.HORIZONS[COMP] for b in range(D.B)]
    n = 0
    for f in sorted(glob.glob(str(data / "counts/*.parquet"))):
        t = pq.read_table(f).to_pandas()
        t = t[t["asset"].isin(ASSETS)]
        C = np.ascontiguousarray(t[cols].to_numpy(dtype=np.uint16))
        rows = [(COMP, aa, int(T), int(u), hk, int(nn), C[i].tobytes(), "spool")
                for i, (aa, T, u, hk, nn) in enumerate(zip(t["asset"], t["start_time"], t["uid"], t["hotkey"], t["n"]))]
        con.executemany("INSERT OR REPLACE INTO ens VALUES(?,?,?,?,?,?,?,?)", rows)
        con.commit(); n += len(rows)
    print("ens rows", n, flush=True)
    sys.exit(0)

# ---------- score ----------
b0 = ts(a.block)
src = Path(a.work)
run = Path(f"{a.work}_{a.variant}_{b0}")
if run.exists():
    shutil.rmtree(run)
shutil.copytree(src, run)
con = R.connect(run)

if a.variant.startswith("fc-"):         # ready-made forecasts: synth/data/<variant>_<pot>.parquet (asset, T, 4 x 32 uint16 counts)
    F = pd.read_parquet(os.path.join(a.model_dir, "data", f"{a.variant}_{POT}.parquet"))
    rows = [(COMP, aa, int(T), 999, "SYNTH_TEST", int(np.frombuffer(c, "uint16")[:32].sum()), c, "spool") for aa, T, c in zip(F["asset"], F["T"], F["counts"])
            if b0 - 4 * 86400 <= T < b0 + bx.BLOCK_S and aa in ASSETS and bx_data.on_stride(COMP, int(T))]
    con.executemany("INSERT OR REPLACE INTO ens VALUES(?,?,?,?,?,?,?,?)", rows)
    born = b0 - 30 * 86400
    con.execute("INSERT OR REPLACE INTO regs(key, uid, born, d0, hotkeys, coldkey, reg_block, ramp_start) VALUES(?,?,?,?,?,?,?,?)",
                (json.dumps([999, 1]), 999, born, json.dumps(0.0), json.dumps(["SYNTH_TEST"]), "", 1, born))
    con.commit()
    print(f"variant {a.variant}: {len(rows)} ready-made forecasts", flush=True)
elif a.variant != "none":
    sys.path.insert(0, a.model_dir)
    import modeling as M
    # generic modifiers: "<base>+hN=v+pv=v+we_hN=v+feat=1" (hN: dispersion scale at horizon N minutes for this pot)
    base_variant, *mods = a.variant.split("+")
    a.variant_full, a.variant = a.variant, base_variant
    if base_variant.startswith(("tuned", "old")):   # research bases from before the 1h implied-vol signal
        M.IV_ADJ_1H = None
        if base_variant != "tuned_feat":            # and without the short-term range/trades features (default since df13b37)
            M.FEAT_SHORT = {}
    if base_variant.startswith("cur"):      # "cur*" keeps meaning the tuned 24h crypto settings (deployed 2026-12-19)
        M.CRYPTO_24H_ORIGINAL = False; M.IV_ADJ_24H = None; M.IV_ADJ_1H = None   # (implied vol only via +iv=K)
    if a.variant == "old":
        M.HALFLIFE_MIN[3600] = 45.0; M.PATH_VOL_SD[3600] = 0.45; M.MINUTE_SEASON = {3600: False, 86400: True}
        M.TWO_SPEED = {}; M.HSCALE = {k: v for k, v in M.HSCALE.items() if k != 3600}
    elif a.variant == "tuned":
        M.HALFLIFE_MIN[3600] = 90.0; M.PATH_VOL_SD[3600] = 0.2; M.MINUTE_SEASON = {3600: True, 86400: True}
        M.TWO_SPEED = {3600: (10.0, 20.0, 240.0)}
        M.HSCALE = dict(M.HSCALE); M.HSCALE[3600] = [(0, 1.05), (5, 1.05), (15, 0.9), (30, 0.9), (60, 0.95), (70, 0.95)]
    elif a.variant == "tuned_h5n":          # tuned 1h, but 5-minute horizon at 0.95 instead of 1.05 (we are wider than the field there)
        M.HALFLIFE_MIN[3600] = 90.0; M.PATH_VOL_SD[3600] = 0.2; M.MINUTE_SEASON = {3600: True, 86400: True}
        M.TWO_SPEED = {3600: (10.0, 20.0, 240.0)}
        M.HSCALE = dict(M.HSCALE); M.HSCALE[3600] = [(0, 0.95), (5, 0.95), (15, 0.9), (30, 0.9), (60, 0.95), (70, 0.95)]
    elif a.variant == "tuned_feat":         # tuned 1h + short-term variance from range / trades / closes
        M.HALFLIFE_MIN[3600] = 90.0; M.PATH_VOL_SD[3600] = 0.2; M.MINUTE_SEASON = {3600: True, 86400: True}
        M.TWO_SPEED = {3600: (10.0, 20.0, 240.0)}; M.FEAT_SHORT = {3600: True}
        M.HSCALE = dict(M.HSCALE); M.HSCALE[3600] = [(0, 1.05), (5, 1.05), (15, 0.9), (30, 0.9), (60, 0.95), (70, 0.95)]
    elif a.variant in ("cur", "dep"):       # cur: tuned 24h crypto; dep: modeling.py defaults as they are
        pass
    elif a.variant == "orig":               # original 24h crypto settings without narrowing / implied vol
        M.HSCALE_C24 = None; M.IV_ADJ_24H = None; M.IV_ADJ_1H = None
    elif a.variant == "cur_pv45":           # deployed, but fatter path-vol mixing for 24h (0.45)
        M.PATH_VOL_SD[86400] = 0.45
    elif a.variant == "orig24_we":          # original 24h model + the weekend/holiday narrowing for equity-type assets
        M.DOW_SEASON = {}; M.PATH_VOL_SD[86400] = 0.45; M.MINUTE_SEASON = {3600: True, 86400: False}
        M.HSCALE = {k: v for k, v in M.HSCALE.items() if k != 86400}
        M.HSCALE_EQ_24H = [(0, 1.0), (1460, 1.0)]
    elif a.variant == "cur_s1":             # deployed, but no 24h crypto dispersion scale
        M.HSCALE = dict(M.HSCALE); M.HSCALE[86400] = [(0, 1.0), (1460, 1.0)]
    elif a.variant == "orig24":             # the original 24h settings (before 2026-12-19)
        M.DOW_SEASON = {}; M.PATH_VOL_SD[86400] = 0.45; M.MINUTE_SEASON = {3600: True, 86400: False}
        M.HSCALE = {k: v for k, v in M.HSCALE.items() if k != 86400}
        M.HSCALE_EQ_24H = [(0, 1.0), (1460, 1.0)]; M.HSCALE_EQ_24H_WEEKEND = [(0, 1.0), (1460, 1.0)]
    elif a.variant.startswith("old_s"):     # old model, uniform dispersion scale
        M.HALFLIFE_MIN[3600] = 45.0; M.PATH_VOL_SD[3600] = 0.45; M.MINUTE_SEASON = {3600: False, 86400: True}
        M.TWO_SPEED = {}; sc = float(a.variant[5:]); M.HSCALE = dict(M.HSCALE); M.HSCALE[3600] = [(0, sc), (70, sc)]
    elif a.variant.startswith("old_pv"):    # old model, other path-vol mixing
        M.HALFLIFE_MIN[3600] = 45.0; M.PATH_VOL_SD[3600] = float(a.variant[6:]); M.MINUTE_SEASON = {3600: False, 86400: True}
        M.TWO_SPEED = {}; M.HSCALE = {k: v for k, v in M.HSCALE.items() if k != 3600}
    def _set(lst, n, v):
        d = dict(lst); d[n] = v
        if COMP != "1h" and n == 1440:
            d[1460] = v
        if COMP == "1h" and n == 60:
            d[70] = v
        if n == 5:
            d[0] = v
        return sorted(d.items())
    tl_ = 3600 if COMP == "1h" else 86400
    # research: "+win=a:b" applies the other modifiers only to our forecasts for rounds starting in
    # [b0 + a h, b0 + b h); every other round keeps the base settings (which rounds move this block's credit?)
    import copy
    win = None
    for m in list(mods):
        if m.startswith("win="):
            win = tuple(float(x) for x in m[4:].split(":")); mods.remove(m)
    _snap = lambda: {k: copy.deepcopy(v) for k, v in vars(M).items()
                     if k.isupper() and isinstance(v, (dict, list, tuple, float, int, bool, str, type(None)))}
    base_state = _snap() if win else None
    for m in mods:
        k, v = m.split("=")
        if k == "tm":                       # tail mix "w:k": share w of paths with k times the volatility
            w_, k_ = (float(x) for x in v.split(":"))
            M.TAIL_MIX = {**M.TAIL_MIX, tl_: (w_, k_)}
            continue
        if k == "ts":
            M.TWO_SPEED = {**M.TWO_SPEED, tl_: tuple(float(x) for x in v.split(":"))}
            continue
        v = float(v)
        if k.startswith("we_h"):
            M.HSCALE_EQ_24H_WEEKEND = _set(M.HSCALE_EQ_24H_WEEKEND, int(k[4:]), v)
        elif k.startswith("h"):
            if POT == "24h_eq":
                M.HSCALE_EQ_24H = _set(M.HSCALE_EQ_24H, int(k[1:]), v)
            else:
                M.HSCALE = dict(M.HSCALE); M.HSCALE[tl_] = _set(M.HSCALE.get(tl_, [(0, 1.0), (70 if tl_ == 3600 else 1460, 1.0)]), int(k[1:]), v)
        elif k == "pv":
            M.PATH_VOL_SD[tl_] = v
        elif k in ("iv", "ivz"):            # implied-vol adjustment of 24h crypto variance; iv: rolling mu, ivz: mu = 0
            import ivsig
            M.IV_GAP = ivsig.TableGap(os.path.join(a.model_dir, "data", "iv_sig.parquet"))
            M.IV_ADJ_24H = {"k": M.IV_PROFILE, "K": v, "mu": "roll" if k == "iv" else 0.0, "alt": 0.8, "clip": 1.0}
        elif k == "iv1h":                   # implied-vol adjustment of the 1h crypto variance, flat weight v
            import ivsig
            if M.IV_GAP is None:
                M.IV_GAP = ivsig.TableGap(os.path.join(a.model_dir, "data", "iv_sig.parquet"))
            M.IV_ADJ_1H = {"k": [(0, 1.0), (70, 1.0)], "K": v, "mu": "roll", "alt": 0.8, "clip": 1.0, "clip_lo": 0.4}
        elif k == "iv1hwd":                 # 1h implied-vol weight v on weekdays, 0.3 on Saturday/Sunday
            import ivsig
            if M.IV_GAP is None:
                M.IV_GAP = ivsig.TableGap(os.path.join(a.model_dir, "data", "iv_sig.parquet"))
            M.IV_ADJ_1H = {"k": [(0, 1.0), (70, 1.0)], "K": v, "K_we": 0.3, "mu": "roll", "alt": 0.8, "clip": 1.0,
                           "clip_lo": 0.4}
        elif k in ("sk", "skrr"):           # 24h crypto skew: sk = constant skewness, skrr = weight on -rrz (options)
            import ivsig
            M.SKEW_24H = {**(M.SKEW_24H or {"cap": 0.45}), ("const" if k == "sk" else "K"): v}
            if k == "skrr" and M.SKEW_GAP is None:
                M.SKEW_GAP = ivsig.SkewTable(os.path.join(a.model_dir, "data", "skew_sig.parquet"))
        elif k == "edgar":                  # variance factor after material SEC filings (equity-type 24h)
            import ivsig
            M.EDGAR_K = v
            M.EDGAR_EVENTS = ivsig.EdgarTable(os.path.join(a.model_dir, "data", "edgar_events.parquet"))
        elif k == "eqmon":                  # variance factor for the first session after a closure (equity-type 24h)
            M.EQ_REOPEN_K = v
        elif k == "eqev":                   # variance factor after NFP / CPI / FOMC / quad witching (equity-type 24h)
            M.EQ_EVENT_K = v
        elif k == "c24h":                   # original 24h crypto settings, dispersion v at 180 min and 24 h
            M.HSCALE_C24 = [(0, 1.0), (30, 1.0), (180, v), (1460, v)]
        elif k == "lo":                     # asymmetric clip of the implied-vol term (max narrowing)
            M.IV_ADJ_24H = {**(M.IV_ADJ_24H or {}), "clip_lo": v}
        elif k == "bl":                     # share of 24h crypto paths from the tuned settings, rest original
            M.BLEND_24H_CRYPTO = v
        elif k == "feat":
            M.FEAT_SHORT = {**M.FEAT_SHORT, tl_: bool(v)}
        elif k == "sc":                     # global width multiplier for this pot
            M.GLOBAL_SCALE = {**M.GLOBAL_SCALE, tl_: v}
        elif k == "dm":                     # zero-mean bootstrap residuals (no drift leak from the context trend)
            M.DEMEAN_RESID = {**M.DEMEAN_RESID, tl_: bool(v)}
        elif k == "cond":                   # per-condition width multipliers from synth/COND_SCALE_v<v>.json
            M.COND_SCALE = json.load(open(os.path.join(a.model_dir, f"COND_SCALE_v{int(v)}.json")))
        elif k in ("cs", "cu", "ch"):       # closed-market variance factor: Saturday / Sunday / holiday (equity-type 24h)
            M.CLOSED_VAR_K = {**M.CLOSED_VAR_K, {"cs": "sat", "cu": "sun", "ch": "hol"}[k]: v}
    if (getattr(M, "IV_ADJ_24H", None) or getattr(M, "IV_ADJ_1H", None)) and getattr(M, "IV_GAP", None) is None:
        import ivsig
        M.IV_GAP = ivsig.TableGap(os.path.join(a.model_dir, "data", "iv_sig.parquet"))
    mod_state = _snap() if win else None
    print("variant", a.variant_full, "HSCALE", M.HSCALE.get(tl_), "EQ", M.HSCALE_EQ_24H, "WE", M.HSCALE_EQ_24H_WEEKEND,
          "PV", M.PATH_VOL_SD, "C24ORIG", getattr(M, "CRYPTO_24H_ORIGINAL", None), "BL", getattr(M, "BLEND_24H_CRYPTO", None),
          flush=True)
    data = Path(a.data)
    closes = {}
    for f in glob.glob(str(data / "binance/*.parquet")):
        d = pd.read_parquet(f)
        cols = [c for c in ("high", "low", "close", "volume", "trades") if c in d.columns]
        closes[Path(f).stem] = d.set_index("ts")[cols].astype(float).sort_index()
    hl = pd.read_parquet(data / "bx_pot_credit/px1m.parquet")
    mts = hl["minute_ts"].astype("int64"); mts = mts // 1000 if mts.median() > 1e11 else mts
    hl["t"] = mts
    for aa, g in hl.groupby("asset"):
        if aa not in closes:
            closes[aa] = pd.Series(g["close"].astype(float).to_numpy(), index=g["t"].to_numpy()).sort_index()
    sig = {(aa, int(T)): float(s) for aa, T, s in con.execute("SELECT asset, T, sigma FROM rmeta WHERE comp=? AND sigma IS NOT NULL", (COMP,))}
    tl, ti = (3600, 60) if COMP == "1h" else (86400, 300)
    rows, t_sim = [], time.time()
    for (aa, T), s in sorted(sig.items()):
        if not (b0 - 4 * 86400 <= T < b0 + bx.BLOCK_S) or aa not in ASSETS or not bx_data.on_stride(COMP, T) or aa not in closes:
            continue
        c = closes[aa]
        ctx = c[(c.index > T - 30 * 86400) & (c.index <= T - 180)]
        if len(ctx) < 1000:
            continue
        ctx = ctx.copy(); ctx.index = pd.to_datetime(ctx.index, unit="s", utc=True)
        if isinstance(ctx, pd.Series):
            ctx = ctx.to_frame("close")
        if win:
            for k_, v_ in (mod_state if b0 + win[0] * 3600 <= T < b0 + win[1] * 3600 else base_state).items():
                setattr(M, k_, v_)
        out = M.simulate(aa, dt.datetime.fromtimestamp(T, dt.timezone.utc).isoformat(), ti, tl, 1000, ctx, seed=T % (2**31))
        cnt = D.counts_from_paths(np.array(out[2:]), s, COMP)
        rows.append((COMP, aa, T, 999, "SYNTH_TEST", int(cnt[0].sum()), np.ascontiguousarray(cnt).tobytes(), "spool"))
    con.executemany("INSERT OR REPLACE INTO ens VALUES(?,?,?,?,?,?,?,?)", rows)
    born = b0 - 30 * 86400
    con.execute("INSERT OR REPLACE INTO regs(key, uid, born, d0, hotkeys, coldkey, reg_block, ramp_start) VALUES(?,?,?,?,?,?,?,?)",
                (json.dumps([999, 1]), 999, born, json.dumps(0.0), json.dumps(["SYNTH_TEST"]), "", 1, born))
    con.commit()
    print(f"variant {a.variant}: {len(rows)} forecasts simulated in {time.time() - t_sim:.0f}s", flush=True)

led = bx_shadow.Ledger(con)
R.set_aside_unregistered(con)
meta = R.published_meta(run, POT, b0)
seed = int(meta["seed"])
kw = {}
for k in ("min_fit_share", "pub_min_fit_share", "recent_fit_share"):
    if meta.get(k):
        kw[k] = float(meta[k])
if meta.get("value_fn") == "mixture":
    kw["absent_fit"] = meta.get("absent_fit") or "house"
bw = bx_data.h0_base_win(POT, b0)
if bw is not None:
    kw["base_win"] = bw
since = b0 - a.lookback * 86400 - bx.BLOCK_S
t_known = b0 + bx.BLOCK_S + (2 * 3600 if COMP == "1h" else 26 * 3600)
t_s = time.time()
pan = bx_shadow.panel(con, led, POT, since, t_known, mixture=False, spec_sig=bool(meta.get("spec_sigma")))
credits, info = pan.block(b0, np.random.default_rng(seed), **kw)
print(f"block {a.block} pot {POT} variant {a.variant}: scored in {time.time() - t_s:.0f}s players={info.get('players')} "
      f"rows_fit={info.get('rows_fit')} rows_eval={info.get('rows_eval')} published players={meta.get('players')}", flush=True)
got = {}
for k, v in credits.items():
    uid, rb = int(k[0]), k[1]
    try:
        rb = int(rb) if rb not in ("unmapped", None, "") else 0
    except (TypeError, ValueError):
        rb = 0
    got[(uid, rb)] = float(v)
pub = R.published_credits(run, POT, b0)
res = R.compare_credits({k: v for k, v in got.items() if k[0] != 999}, pub)
vals = sorted(got.values(), reverse=True)
ours = [v for k, v in got.items() if k[0] == 999]
if ours:
    o = ours[0]
    print(f"OURS {getattr(a, 'variant_full', a.variant)} block {a.block}: credit {o:+.4f} rank {vals.index(o) + 1} of {len(vals)}; "
          f"p90 {np.quantile(vals, 0.9):+.4f} max {vals[0]:+.4f}", flush=True)
json.dump(dict(variant=a.variant, block=a.block, ours=ours[0] if ours else None, compare=res,
               credits={f"{u}:{r}": v for (u, r), v in got.items()}), open(f"{run}.json", "w"), default=str)
shutil.rmtree(run, ignore_errors=True)
