"""One start time: values of a published forecast, two open ensemble means and the reanalysis at a set of grid cells.
Usage: w4.py YYYYMMDDHH [members]"""
import json, os, sys, time, io, re, subprocess, threading, concurrent.futures as cf, urllib.request, datetime as dt, collections
import numpy as np, numcodecs, eccodes, fsspec, h5py
R = dt.datetime.strptime(sys.argv[1], "%Y%m%d%H"); NM = int(sys.argv[2]) if len(sys.argv) > 2 else 51
os.makedirs("out", exist_ok=True); T0 = time.time()
def log(*a): print(f"[{time.time()-T0:6.0f}s]", *a, flush=True)
def get(u, rng=None, tries=7):
    for k in range(tries):
        try:
            h = {"User-Agent": "python"}
            if rng: h["Range"] = f"bytes={rng[0]}-{rng[1]}"
            return urllib.request.urlopen(urllib.request.Request(u, headers=h), timeout=120).read()
        except Exception as e:
            if "404" in str(e) or k == tries - 1: raise
            time.sleep(1.5 * 2 ** k * (0.7 + 0.6 * np.random.rand()))
NLA, NLO = 721, 1440
# ---- weights of the published scoring rule (orientation: lat -90..90, lon -180..179.75)
if not os.path.isdir("/tmp/zeus"): subprocess.run(["git", "clone", "-q", "--depth", "1", "https://github.com/Orpheus-AI/Zeus", "/tmp/zeus"], check=True)
W = "/tmp/zeus/zeus/data/weights/"
latw = np.load(W + "latitude_weights_for_rmse.npy").reshape(-1)
def scal(f):
    z = np.load(W + f); a = z[z.files[0]]; return np.asarray(a, dtype=np.float64)
sw = {"u": scal("new_wind_scalars.npz"), "s": scal("new_solar_scalars.npz"), "t": scal("new_temperature_scalars.npz")}; sw["v"] = sw["u"]
log("weights", latw.shape, {k: (v.shape, float(v.min()), float(v.max())) for k, v in sw.items()})
G = {}
for k, v in sw.items():
    g = v * latw[:, None]; G[k] = (g / g.mean()).astype(np.float32)
VAR = {"t": ("2m_temperature", "2t"), "u": ("100m_u_component_of_wind", "100u"), "v": ("100m_v_component_of_wind", "100v"), "s": ("surface_solar_radiation_downwards", "ssrd")}
H = [6 * k for k in range(0, 61)]          # hours after R
# ---- truth
Z = "https://storage.googleapis.com/gcp-public-data-arco-era5/ar/full_37-1h-0p25deg-chunk-1.zarr-v3"
BL = numcodecs.Blosc()
def era(var, t):
    i = int((t - dt.datetime(1900, 1, 1)).total_seconds() // 3600)
    a = np.frombuffer(BL.decode(get(f"{Z}/{VAR[var][0]}/{i}.0.0")), dtype="<f4").reshape(NLA, NLO)
    return np.roll(a[::-1], NLO // 2, axis=1)     # -> lat -90..90, lon -180..
pool = cf.ThreadPoolExecutor(24)
def truth(var):
    if var != "s": return np.stack(list(pool.map(lambda h: era(var, R + dt.timedelta(hours=h)), H)))
    out = np.zeros((len(H), NLA, NLO), np.float32)
    def six(k): return k, sum(era("s", R + dt.timedelta(hours=H[k] - j)) for j in range(6)) / 21600.0
    for k, a in pool.map(six, range(1, len(H))): out[k] = a
    return out
# ---- published forecast
sib = [s["rfilename"] for s in json.loads(get("https://huggingface.co/api/datasets/orpheus-zeus/Zeus-API-forecasts"))["siblings"]]
def published(var):
    f = [x for x in sib if x.startswith(f"{VAR[var][0]}/{R:%Y%m%d%H}/")]
    if not f: return None, None
    p = f"/tmp/{var}.nc"; u = "https://huggingface.co/datasets/orpheus-zeus/Zeus-API-forecasts/resolve/main/" + f[0]
    subprocess.run(["curl", "-sSfL", "--retry", "5", "-o", p, u], check=True)
    d = h5py.File(p, "r")[VAR[var][0]]
    if var != "s": a = d[0:361:6]
    else:
        x = d[()]; a = np.zeros((61, NLA, NLO), np.float32)
        for k in range(1, 61): a[k] = x[6 * k - 5:6 * k + 1].mean(0)
    os.remove(p); return a.astype(np.float32), re.search(r"miner_(.{8})", f[0]).group(1)
# ---- open ensembles, run 12 h before the start
RUN = R - dt.timedelta(hours=12)
MIR = ["https://storage.googleapis.com/ecmwf-open-data", "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com"]
def g2(path, rng=None):
    e = None
    for m in MIR + MIR:
        try: return get(f"{m}/{path}", rng, tries=3)
        except Exception as x: e = x
    raise e
def dec(b):
    h = eccodes.codes_new_from_message(b)
    try:
        v = eccodes.codes_get_values(h); lo = eccodes.codes_get(h, "longitudeOfFirstGridPointInDegrees"); la = eccodes.codes_get(h, "latitudeOfFirstGridPointInDegrees")
    finally: eccodes.codes_release(h)
    a = v.reshape(NLA, NLO)
    if la > 0: a = a[::-1]
    if abs(lo) < 1: a = np.roll(a, NLO // 2, axis=1)
    return a.astype(np.float32)
def ensemble(kind):
    """mean over members at the 61 times; leads beyond 360 h use the 360 h field (ssrd: last 6 h slot of that day time)"""
    base = f"{RUN:%Y%m%d}/{RUN:%H}z/" + ("aifs-ens" if kind == "A" else "ifs") + "/0p25/enfo/" + f"{RUN:%Y%m%d%H}0000-"
    leads = sorted({min(12 + h, 360) for h in H} | {6})
    S = {v: {l: None for l in leads} for v in VAR}; N = collections.Counter(); lk = threading.Lock()
    jobs = []
    for l in leads:
        for suf in (["pf", "cf"] if kind == "A" else ["ef"]):
            try: ix = [json.loads(x) for x in g2(f"{base}{l}h-enfo-{suf}.index").decode().splitlines()]
            except Exception as e: log("no index", kind, l, suf, repr(e)[:80]); continue
            for q in ix:
                if q.get("levtype") != "sfc" or q.get("type") not in ("pf", "cf"): continue
                v = {"2t": "t", "100u": "u", "100v": "v", "ssrd": "s"}.get(q["param"])
                if v is None or int(q.get("number", 0) or 0) >= NM: continue
                jobs.append((v, l, f"{base}{l}h-enfo-{suf}.grib2", q["_offset"], q["_length"]))
    log(kind, "messages", len(jobs), "MB", round(sum(j[4] for j in jobs) / 1e6))
    err = collections.Counter()
    def one(j):
        v, l, p, o, n = j
        try: a = dec(g2(p, (o, o + n - 1)))
        except Exception as e:
            with lk: err[repr(e)[:60]] += 1
            return
        with lk:
            if S[v][l] is None: S[v][l] = a.astype(np.float64)
            else: S[v][l] += a
            N[(v, l)] += 1
    list(pool.map(one, jobs))
    log(kind, "done", "min members", min(N.values()), "max", max(N.values()), "errors", dict(err))
    M = {}
    for v in VAR:
        m = {l: (S[v][l] / N[(v, l)]).astype(np.float32) for l in leads if N[(v, l)]}
        if v != "s": M[v] = np.stack([m[min(12 + h, 360)] for h in H])
        else:
            out = np.zeros((61, NLA, NLO), np.float32)
            for k in range(1, 61):
                l = 12 + H[k]
                while l > 360: l -= 24
                out[k] = (m[l] - m.get(l - 6, 0 * m[l])) / 21600.0
            M[v] = np.maximum(out, 0)
    return M
def cells(g):
    f = g.astype(np.float64).ravel(); f = f / f.sum(); o = np.argsort(-f); c = np.cumsum(f[o]); n = int(np.searchsorted(c, 0.80)) + 1
    top = o[:n]; rest = o[n:]; rng = np.random.default_rng(0); p = f[rest]; q = p.sum()
    smp = rest[rng.choice(len(rest), 9000, p=p / q)]
    return np.concatenate([top, smp]), np.concatenate([f[top], np.full(len(smp), q / len(smp))])
CE = {}
for k in ("t", "u", "s"): CE[k] = cells(G[k])
CE["v"] = CE["u"]
A = ensemble("A"); I = ensemble("I"); out = {}
for v in VAR:
    T = truth(v); P, who = published(v); ix, w = CE[v]; off = 273.15 if v == "t" else 0.0
    f = lambda x: (x.reshape(61, -1)[:, ix] - off).astype(np.float16)
    out[v + "_T"] = f(T); out[v + "_A"] = f(A[v]); out[v + "_I"] = f(I[v])
    if P is not None: out[v + "_P"] = f(P)
    out[v + "_ix"] = ix.astype(np.int32); out[v + "_w"] = w; out[v + "_who"] = np.array(who or "")
    k0 = 1 if v == "s" else 0
    for n, x in (("P", P), ("A", A[v]), ("I", I[v])):
        if x is None: continue
        e = (x - T)[k0:]; full = 0.5 * (float((e ** 2 * G[v]).mean()) ** .5 + float((np.abs(e) * G[v]).mean()))
        y = (out[v + "_" + n].astype(np.float64) - out[v + "_T"])[k0:]; red = 0.5 * (float(((y ** 2) @ w).mean()) ** .5 + float((np.abs(y) @ w).mean()))
        log(v, n, "score full %.4f cells %.4f" % (full, red))
    del T, P
np.savez_compressed(f"cells_{R:%Y%m%d%H}.npz", **out); log("saved", os.path.getsize(f"cells_{R:%Y%m%d%H}.npz") / 1e6, "MB")
