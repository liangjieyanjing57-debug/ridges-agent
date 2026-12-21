"""Pass 2: the density credit (bx_density) and the blend weights (bx_em_weights): docstrings, constants, block()."""
import inspect, os, sys
V = sys.argv[1]
sys.path.insert(0, V); sys.path.insert(0, os.path.join(V, "tools"))
from sn50 import bx_density as D, bx_em_weights as E
for mod in (D, E):
    print("\n" + "=" * 30, mod.__name__, "\n", (mod.__doc__ or "").strip()[:6000])
    for name, obj in inspect.getmembers(mod):
        if name.startswith("__") or getattr(obj, "__module__", None) != mod.__name__:
            continue
        if inspect.isfunction(obj) or inspect.isclass(obj):
            try:
                sig = str(inspect.signature(obj))
            except Exception:
                sig = ""
            print(f"\n--- {name}{sig}\n{(inspect.getdoc(obj) or '').strip()[:2500]}")
        elif isinstance(obj, (int, float, str, tuple, dict, list)) and name.isupper():
            print(f"CONST {name} = {repr(obj)[:300]}")
print("\n" + "=" * 30, "DensityPanel source")
print(inspect.getsource(D.DensityPanel)[:40000])
