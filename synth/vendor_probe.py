"""Pass 1: what is in the scoring package, and how does a block get its credit (docstrings, signatures, the block method)."""
import inspect, os, sys
V = sys.argv[1]
sys.path.insert(0, V); sys.path.insert(0, os.path.join(V, "tools"))
for root, dirs, files in os.walk(V):
    for f in sorted(files):
        p = os.path.join(root, f)
        if f.endswith(".py"):
            print(f"{os.path.relpath(p, V)}  {sum(1 for _ in open(p))} lines")
from sn50 import bx, bx_shadow
for mod in (bx, bx_shadow):
    print("\n" + "=" * 30, mod.__name__, "\n", (mod.__doc__ or "").strip()[:3000])
    for name, obj in inspect.getmembers(mod):
        if name.startswith("__") or getattr(obj, "__module__", None) != mod.__name__:
            continue
        if inspect.isfunction(obj) or inspect.isclass(obj):
            try:
                sig = str(inspect.signature(obj))
            except Exception:
                sig = ""
            doc = (inspect.getdoc(obj) or "").strip()
            print(f"\n--- {name}{sig}\n{doc[:1500]}")
        elif isinstance(obj, (int, float, str, tuple, dict)) and name.isupper():
            print(f"CONST {name} = {repr(obj)[:200]}")
print("\n" + "=" * 30, "panel / block source")
print(inspect.getsource(bx_shadow.panel)[:20000])
