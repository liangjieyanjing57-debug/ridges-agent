"""Evaluate LightGBM text models with numpy only (no extra package on the server). Numerical splits only."""
import numpy as np


class Forest:
    def __init__(self, text):
        names = [l for l in text.split("\n") if l.startswith("feature_names=")][0].split("=", 1)[1].split()
        self.names = names; T = []
        for blk in text.split("\nTree=")[1:]:
            d = dict(l.split("=", 1) for l in blk.split("\n") if "=" in l); n = int(d["num_leaves"]); lv = np.array(d["leaf_value"].split(), float)
            if n == 1:
                T.append((np.array([0]), np.array([np.inf]), np.array([0]), np.array([-1]), np.array([-1]), lv)); continue
            assert int(d.get("num_cat", 0)) == 0, "categorical split"
            T.append((np.array(d["split_feature"].split(), int), np.array(d["threshold"].split(), float), np.array(d["decision_type"].split(), int),
                      np.array(d["left_child"].split(), int), np.array(d["right_child"].split(), int), lv))
        m = max(len(t[0]) for t in T); L_ = max(len(t[5]) for t in T); k = len(T)
        pad = lambda i, w, dt, fill: np.stack([np.concatenate([t[i].astype(dt), np.full(w - len(t[i]), fill, dt)]) for t in T])
        self.f, self.th, self.dt, self.l, self.r, self.v = pad(0, m, int, 0), pad(1, m, float, 0.), pad(2, m, int, 0), pad(3, m, int, -1), pad(4, m, int, -1), pad(5, L_, float, 0.)
        self.k = k; self.depth = m + 1

    KEYS = (("f", "int16"), ("th", "float64"), ("dt", "int8"), ("l", "int16"), ("r", "int16"), ("v", "float64"))

    def save(self, path):
        np.savez_compressed(path, names=np.array(self.names), **{k: getattr(self, k).astype(t) for k, t in self.KEYS})

    @classmethod
    def load(cls, path):
        """parsed arrays written by save(): much faster than reading the text model"""
        z = np.load(path); o = cls.__new__(cls); o.names = [str(n) for n in z["names"]]
        for k, _ in cls.KEYS: a = z[k]; setattr(o, k, a.astype(int) if a.dtype.kind == "i" else a)
        o.k, m = o.f.shape; o.depth = m + 1; return o

    def predict_row(self, x):
        """x: dict feature -> value"""
        X = np.array([x.get(n, np.nan) for n in self.names], float); i = np.zeros(self.k, int); a = np.arange(self.k)
        for _ in range(self.depth):
            on = i >= 0
            if not on.any(): break
            j, q = i[on], a[on]; f = X[self.f[q, j]]; dt = self.dt[q, j]; miss = (dt >> 2) & 3; nan = np.isnan(f)
            f0 = np.where(nan & (miss != 2), 0.0, f); left = f0 <= self.th[q, j]
            left = np.where(nan & (miss == 2), (dt & 2) > 0, left)
            i[on] = np.where(left, self.l[q, j], self.r[q, j])
        return float(self.v[a, ~i].sum())
