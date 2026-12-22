"""Pass 5 (same scope as passes 2-3, user-approved 2026-12-22): re-read how a block's credit is computed."""
import inspect, os, sys
V = sys.argv[1]
sys.path.insert(0, V); sys.path.insert(0, os.path.join(V, "tools"))
from sn50 import bx_density as D
print("=" * 30, "bx_density doc\n", (D.__doc__ or "").strip()[:7000])
print("\n" + "=" * 30, "bx_density.MixtureGame source")
print(inspect.getsource(D.MixtureGame)[:30000])
print("\n" + "=" * 30, "bx_density.block_credit source")
print(inspect.getsource(D.block_credit)[:12000])
print("ENDPASS5")
