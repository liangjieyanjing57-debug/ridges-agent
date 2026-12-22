"""Runs replay_drive.py score with a recorder that keeps numbers only (array shapes, scalars, a few arrays) from the
scoring run, so our own approximation can be compared step by step. No source text is recorded or printed.
  python -I diag.py OUT.npz <replay_drive.py args...>"""
import collections, io, json, os, runpy, sys, threading
import numpy as np
out, args = sys.argv[1], sys.argv[2:]
V = os.path.realpath(args[args.index("--vendor") + 1])
here = os.path.dirname(os.path.realpath(__file__))
KEEP = json.loads(os.environ.get("DIAG_KEEP", "[]"))        # second pass: ["func:local", ...] stored for every call (up to DIAG_MAX)
MAXN = int(os.environ.get("DIAG_MAX", "2"))
CAP = float(os.environ.get("DIAG_CAP_MB", "150")) * 1e6
calls, order, desc, store, used = collections.Counter(), [], {}, {}, [0.0]


def d(v, depth=0):
    if isinstance(v, np.ndarray):
        return f"nd{v.shape}{v.dtype}" + (f"={v.ravel()[:4].tolist()}" if v.dtype.kind in "fiub" and v.size and v.size <= 4 else "")
    if isinstance(v, (bool, int, float, type(None), np.floating, np.integer)):
        return repr(v)[:40]
    if isinstance(v, str):
        return f"str[{len(v)}]" if len(v) > 24 else repr(v)
    if isinstance(v, dict) and depth < 2:
        return "{" + ", ".join(f"{str(k)[:24]}: {d(x, depth + 1)}" for k, x in list(v.items())[:14]) + f"}}#{len(v)}"
    if isinstance(v, (list, tuple)) and depth < 2:
        return f"{type(v).__name__}#{len(v)}[" + ", ".join(d(x, depth + 1) for x in list(v)[:8]) + "]"
    return type(v).__name__


def hook(fr, ev, arg):
    if ev != "return":
        return
    co = fr.f_code
    if not co.co_filename.startswith(V):
        return
    k = f"{os.path.basename(co.co_filename)}:{getattr(co, 'co_qualname', co.co_name)}"
    calls[k] += 1
    n = calls[k]
    if n <= 2:
        back = fr.f_back.f_code if fr.f_back else None
        desc[f"{k}#{n}"] = dict(caller=(getattr(back, "co_qualname", "") if back else ""), ret=d(arg),
                               loc={a: d(b) for a, b in fr.f_locals.items() if a != "self"})
        order.append(f"{k}#{n}")
    for a, b in list(fr.f_locals.items()) + [("return", arg)]:
        want = f"{k}:{a}" in KEEP
        if not (want and n <= MAXN) and not (not KEEP and n <= 1):
            continue
        items = [(a, b)] if isinstance(b, np.ndarray) else ([(f"{a}.{i}", x) for i, x in enumerate(b)] if isinstance(b, tuple) and len(b) <= 12 else [])
        for a2, x in items:
            if isinstance(x, np.ndarray) and x.dtype.kind in "fiub" and 32 <= x.size and used[0] + x.size * 4 < CAP and (want or x.size <= 3e6):
                y = x.astype("float32") if x.dtype.kind == "f" else (x.astype("int32") if x.dtype.kind in "iu" else x.copy())
                store[f"{k}#{n}:{a2}"] = y
                used[0] += y.nbytes


sys.argv = [os.path.join(here, "replay_drive.py")] + args
threading.setprofile(hook)
sys.setprofile(hook)
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
finally:
    sys.setprofile(None)
    threading.setprofile(None)
    store["META"] = np.frombuffer(json.dumps(dict(calls=dict(calls), order=order, desc=desc)).encode(), dtype="uint8")
    np.savez_compressed(out, **store)
    print("diag: functions", len(calls), "arrays", len(store), "MB", round(used[0] / 1e6, 1), flush=True)
