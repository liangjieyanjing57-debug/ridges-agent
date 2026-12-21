"""Pass 4: the numeric rules (constants of bx and bx_density) and today's fit-share thresholds."""
import inspect, os, sys, time
V = sys.argv[1]
sys.path.insert(0, V); sys.path.insert(0, os.path.join(V, "tools"))
from sn50 import bx, bx_density as D, bx_shadow as S
for mod in (bx, D):
    print("=" * 20, mod.__name__)
    for name, obj in inspect.getmembers(mod):
        if name.isupper() and isinstance(obj, (int, float, str, tuple, bool)):
            print(f"{name} = {repr(obj)[:200]}")
now = time.time()
print("min_fit_share", S.min_fit_share(now), "pub_min_fit_share", S.pub_min_fit_share(now), "recent_fit_share", S.recent_fit_share(now),
      "spec_sigma", S.spec_sigma(now))
