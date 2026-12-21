"""Pass 3: how fit and eval rows of a block are chosen (bx_data.DensityPanel), and the mixture game (MixtureGame)."""
import inspect, os, sys
V = sys.argv[1]
sys.path.insert(0, V); sys.path.insert(0, os.path.join(V, "tools"))
from sn50 import bx_data as BD, bx_density as D
print("=" * 30, "bx_data doc\n", (BD.__doc__ or "").strip()[:5000])
for name, obj in inspect.getmembers(BD):
    if name.isupper() and isinstance(obj, (int, float, str, tuple, dict, list)):
        print(f"CONST {name} = {repr(obj)[:300]}")
print("\n" + "=" * 30, "bx_data.DensityPanel source")
print(inspect.getsource(BD.DensityPanel)[:30000])
print("\n" + "=" * 30, "bx_density.MixtureGame source")
print(inspect.getsource(D.MixtureGame)[:25000])
print("\n" + "=" * 30, "bx_density.block_credit source")
print(inspect.getsource(D.block_credit)[:8000])
