"""Homogenized, steady 2-D plate; two faces exchanging heat. No edge losses."""

from .mesh import raster, matrix
import numpy as np
from scipy.sparse.linalg import spsolve
from scipy.sparse import diags


class Heat:
    def __init__(self, b, step=0.25):
        self.step = step
        rows = list(raster(b["outline"], step))
        self.left = min(i for j, i, e in rows)
        self.top = min(j for j, i, e in rows)
        self.q = np.zeros(
            (
                max(j for j, i, e in rows) - self.top + 1,
                max(e for j, i, e in rows) - self.left,
            )
        )
        self.inside = np.zeros_like(self.q, dtype=bool)
        for j, i, e in rows:
            self.inside[j - self.top, i - self.left : e - self.left] = True
        self.area = self.inside.sum() * step**2
        self.moved = 0

    def deposit(self, x, y, w):
        j = (y / self.step).astype(int) - self.top
        i = (x / self.step).astype(int) - self.left
        if (j < 0).any() or (i < 0).any():
            raise ValueError("off board")
        np.add.at(self.q, (j, i), w * 0.001)

    def operator(self, sheet, h):
        mask = self.inside
        id = np.full(mask.shape, -1)
        n = int(mask.sum())
        id[mask] = np.arange(n)
        a = np.r_[id[:-1].ravel(), id[:, :-1].ravel()]
        b = np.r_[id[1:].ravel(), id[:, 1:].ravel()]
        ok = (a >= 0) & (b >= 0)
        L = matrix(a[ok], b[ok], np.full(ok.sum(), 1 / sheet), n)
        leak = 2 * h * (self.step * 0.001) ** 2
        return L + diags(np.full(n, leak)), leak

    def solve(self, sheet, h):
        mask = self.inside
        op, leak = self.operator(sheet, h)
        if self.q[~mask].sum() > 1e-7:
            raise ValueError("thermal grid clipped")
        theta = spsolve(op, self.q[mask], permc_spec="MMD_AT_PLUS_A")
        if abs(theta.sum() * leak - self.q.sum()) > 1e-7:
            raise ValueError("heat balance")
        field = np.full(mask.shape, np.nan)
        field[mask] = theta
        return field

    def coord(self, k):
        j, i = np.unravel_index(k, self.q.shape)
        return (i + self.left + 0.5) * self.step, (j + self.top + 0.5) * self.step
