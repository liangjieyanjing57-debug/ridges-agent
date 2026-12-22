"""build the server package: python pack.py OUTDIR LABDIR HLDIR  (models as parsed arrays, checked against the text files)"""
import glob, json, os, shutil, sys, numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from trees import Forest
out, lab, hl = sys.argv[1:4]; here = os.path.dirname(os.path.abspath(__file__)); shutil.rmtree(out, ignore_errors=True); os.makedirs(f"{out}/nf/models/hl")
for f in ("engine.py", "live.py", "trees.py", "vlib.py", "q30.npy"): shutil.copy(f"{here}/{f}", f"{out}/nf/")
for f in ("clib.py", "elib.py", "events.py"): shutil.copy(f"{here}/../lab/{f}", f"{out}/nf/")
for f in ("live_sim.py", "push_miner.py"): shutil.copy(f"{here}/../{f}", out)
rng = np.random.default_rng(0); n = 0; worst = 0.0
def conv(src, dst):
    global n, worst
    a = Forest(open(src).read()); a.save(dst); b = Forest.load(dst)
    for _ in range(20):
        x = {k: (np.nan if rng.random() < .05 else rng.normal() * 3) for k in a.names}; worst = max(worst, abs(a.predict_row(x) - b.predict_row(x)))
    n += 1
for pot in ("1h", "24h_crypto", "24h_eq"):
    d = f"{out}/nf/models/m_{pot}"; os.makedirs(d); shutil.copy(f"{lab}_{pot}/meta.json", d)
    for f in sorted(glob.glob(f"{lab}_{pot}/h*.txt")): conv(f, f"{d}/{os.path.basename(f)[:-4]}.npz")
for f in glob.glob(f"{hl}/*.txt"): conv(f, f"{out}/nf/models/hl/{os.path.basename(f)[:-4]}.npz")
shutil.copy(f"{hl}/meta.json", f"{out}/nf/models/hl/"); print("models", n, "largest difference to the text files", worst)
