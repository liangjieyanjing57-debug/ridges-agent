"""which bin does the scorer give to a path whose price does not change, and to one tick up / down? prints bin numbers only"""
import sys; sys.path.insert(0, sys.argv[1]); import numpy as np
from sn50 import bx_density as D
s = 0.003
for comp, n, st in (("24h", 289, 1), ("1h", 61, 5)):
    for nme, d in (("unchanged", 0.0), ("up", 1e-6), ("down", -1e-6)):
        p = np.full((1000, n), 57.85); p[:, 1:] = 57.85 * (1 + d); c = np.asarray(D.counts_from_paths(p, s, comp)); print(comp, nme, "bins", [int(x) for x in c.reshape(4, -1).argmax(1)], "count", int(c.reshape(4, -1).max()))
