"""build the server package of version 3: python pack.py OUTDIR LABPREFIX HLDIR  (trees as parsed arrays, checked against the text files)"""
import glob, json, os, shutil, sys, numpy as np
H = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, f"{H}/../nf"); from trees import Forest
out, lab, hl = sys.argv[1:4]; D = f"{out}/nf3"; shutil.rmtree(out, ignore_errors=True); os.makedirs(f"{D}/models/hl"); open(f"{D}/__init__.py", "w").write('"""SN50 forecaster, version 3"""\n')
def put(src, *rep):
    s = open(src).read()
    for a, b in rep: assert a in s, (src, a); s = s.replace(a, b)
    open(f"{D}/{os.path.basename(src)}", "w").write(s)
put(f"{H}/engine.py"); put(f"{H}/live.py"); put(f"{H}/../nf/trees.py"); put(f"{H}/../lab/clib.py"); put(f"{H}/../lab/events.py")
put(f"{H}/../lab/elib.py", ('sys.path.insert(0, "synth/lab")\nimport clib as L', "from . import clib as L")); put(f"{H}/../nf/vlib.py", ("import clib as L", "from . import clib as L")); put(f"{H}/../nf/v3lib.py", ("import clib as L, elib as E", "from . import clib as L, elib as E"))
for f in ("q30.npy", "q3.npy"): shutil.copy(f"{H}/../nf/{f}", D)
for f in ("live_sim.py", "push_miner.py"): shutil.copy(f"{H}/../{f}", out)
rng = np.random.default_rng(0); n = 0; worst = 0.0
def conv(src, dst):
    global n, worst
    a = Forest(open(src).read()); a.save(dst); b = Forest.load(dst); n += 1
    for _ in range(10):
        x = {k: (np.nan if rng.random() < .05 else rng.normal() * 3) for k in a.names}; worst = max(worst, abs(a.predict_row(x) - b.predict_row(x)))
for pot in ("1h", "24h_crypto", "24h_eq"):
    d = f"{D}/models/m_{pot}"; os.makedirs(d); shutil.copy(f"{lab}_{pot}/meta.json", d)
    for f in sorted(glob.glob(f"{lab}_{pot}/h*_[0-9b].txt")): conv(f, f"{d}/{os.path.basename(f)[:-4]}.npz")
    for f in glob.glob(f"{lab}_{pot}/h*_net.npz") + glob.glob(f"{lab}_{pot}/seas_*.npz"): shutil.copy(f, d)
for f in glob.glob(f"{hl}/*.txt"): conv(f, f"{D}/models/hl/{os.path.basename(f)[:-4]}.npz")
shutil.copy(f"{hl}/meta.json", f"{D}/models/hl/"); print("trees", n, "largest difference to the text files", worst, "| size", sum(os.path.getsize(f) for f in glob.glob(f"{D}/**/*", recursive=True) if os.path.isfile(f)) // 1000000, "MB")
