"""DC finite volume model. Internal units: mm, mOhm, A, mV, mW."""

import numpy as np, math
from scipy import sparse as sp
from scipy.sparse.linalg import splu


def raster(poly, h):
    # Even-odd scanline; supports KiCad's fractured zone holes. Global cell centres.
    for rings in poly:
        runs = {}
        for ring in rings:
            for (x, y), (u, v) in zip(ring, ring[1:] + ring[:1]):
                if v == y:
                    continue
                for j in range(
                    math.ceil(min(y, v) / h - 0.5), math.ceil(max(y, v) / h - 0.5)
                ):
                    q = (x + (u - x) * ((j + 0.5) * h - y) / (v - y)) / h
                    runs.setdefault(j, []).append(math.ceil(q - 0.5))
        for j, xs in runs.items():
            xs.sort()
            if len(xs) % 2:
                raise ValueError("open polygon")
            for i in range(0, len(xs), 2):
                if xs[i] < xs[i + 1]:
                    yield j, xs[i], xs[i + 1]


def rho(c):
    return c["rho20_ohm_m"] * 1e6 * (1 + c["alpha_K"] * (c["copper_C"] - 20))


def barrel(d, c):
    t = c["plating_um"] / 1000
    return math.pi * t * (d + t)


def matrix(a, b, r, n):
    w = 1 / r
    L = sp.coo_matrix((-w, (a, b)), shape=(n, n)).tocsr()
    return (
        L + L.T + sp.diags(np.bincount(a, w, n) + np.bincount(b, w, n), dtype=float)
    ).tocsc()


class Network:
    def __init__(self, board, names, ports, loads, h, c, bridges=(), uniform=False):
        self.h = h
        self.names = names
        draws = []
        vias = []
        pads = {}
        for name in names:
            g = board["nets"][name]
            draws += g["tracks"] + g["zones"]
            for pin, (l, p, _, _) in g["pads"].items():
                pads[pin] = (l, p)
                draws.append((l, p))
            vias.extend((x, y, d, w, name) for x, y, d, w in g["vias"])
        self.vias = vias
        corners = [q for _, p in draws for rings in p for q in rings[0]] + [
            v[:2] for v in vias
        ]
        x0, y0 = np.floor(np.min(corners, axis=0) / h).astype(int) - int(1 / h) - 2
        X, Y = (
            np.ceil(np.max(corners, axis=0) / h).astype(int) + int(1 / h) + 3 - [x0, y0]
        )
        self.x0, self.y0 = x0, y0
        cells = np.zeros((6, Y, X), dtype=np.int32)

        def pix(l, p):
            for j, i, e in raster(p, h):
                yield l, j - y0, slice(i - x0, e - x0)

        for l, p in draws:
            for ix in pix(l, p):
                cells[ix] = 1

        def disk(x, y, d):
            a, b = x / h - x0 - 0.5, y / h - y0 - 0.5
            u, v = np.ogrid[
                math.floor(b - d / h) : math.ceil(b + d / h) + 1,
                math.floor(a - d / h) : math.ceil(a + d / h) + 1,
            ]
            j, i = np.nonzero((u - b) ** 2 + (v - a) ** 2 <= (d / (2 * h)) ** 2)
            return j + u[0, 0], i + v[0, 0]

        for x, y, d, w, nm in vias:
            j, i = disk(x, y, w)
            cells[:, j, i] = 1
        # Collapse ideal contacts and each barrel circumference. Negative tags.
        portidx = {}
        sample = {}
        tag = 0
        for pinset in ports:
            tag += 1
            portidx[pinset] = tag
            if uniform and not pinset.startswith("R1_"):
                sample[pinset] = [ix for pin in ports[pinset] for ix in pix(*pads[pin])]
                continue
            for pin in ports[pinset]:
                for ix in pix(*pads[pin]):
                    if np.any((cells[ix] < 0) & (cells[ix] != -tag)):
                        raise ValueError("overlap contacts")
                    cells[ix] = -tag
            if not np.any(cells == -tag):
                raise ValueError("unmeshed port")
        vtags = []
        for x, y, d, w, nm in vias:
            j, i = disk(x, y, d)
            if not len(j):
                raise ValueError("mesh misses via")
            tags = []
            for l in range(6):
                old = set(-cells[l, j, i])
                old.discard(-1)
                if len(old) > 1:
                    raise ValueError("ambiguous barrel")
                if not old:
                    tag += 1
                t = next(iter(old)) if old else tag
                cells[l, j, i] = -t
                tags.append(t - 1)
            vtags.append(tags)
        n = tag + np.count_nonzero(cells == 1)
        cells[cells == 1] = np.arange(tag + 1, n + 1, dtype=np.int32)
        np.abs(cells, out=cells)
        cells -= 1
        self.contact = {}
        for p, v in portidx.items():
            self.contact[p] = (
                np.unique(np.concatenate([cells[ix] for ix in sample[p]]))
                if p in sample
                else np.array([v - 1])
            )
        aa = []
        bb = []
        rr = []
        meta = []
        for l, grid in enumerate(cells):
            for axis in range(2):
                a, b = (
                    (grid[:-1], grid[1:]) if axis == 0 else (grid[:, :-1], grid[:, 1:])
                )
                j, i = np.where((a >= 0) & (b >= 0) & (a != b))
                aa.append(a[j, i])
                bb.append(b[j, i])
                rr.append(np.full(len(j), rho(c) * 1000 / c["foil_um"][l]))
                meta.append((l, axis, j.astype("int32"), i.astype("int32")))
        self.meta = meta
        self.nxy = sum(map(len, aa))
        self.nv = len(vias) * 5
        if vias:
            vt = np.array(vtags, dtype=np.int32)
            aa.append(vt[:, :-1].ravel())
            bb.append(vt[:, 1:].ravel())
            rr.append(
                np.outer(
                    [rho(c) * board["thickness_mm"] / barrel(v[2], c) for v in vias],
                    c["gap_fraction"],
                ).ravel()
            )
        for p, q, r in bridges:
            aa.append([portidx[p] - 1])
            bb.append([portidx[q] - 1])
            rr.append([r])
        a, b, r = np.concatenate(aa), np.concatenate(bb), np.concatenate(rr)
        del aa, bb, rr, cells, grid
        L = matrix(a, b, r, n)
        nc, labels = sp.csgraph.connected_components(L, directed=False)
        root = labels[self.contact[loads[0][0]][0]]
        for p, ids in self.contact.items():
            if not len(ids) or np.any(labels[ids] != root):
                raise ValueError(f"unconnected {p} at grid {h}")
        self.detached = int(np.sum(labels != root))
        live = labels == root
        live[self.contact[loads[0][0]][0]] = False
        M = L[live][:, live]
        del L
        lu = splu(
            M,
            permc_spec="MMD_AT_PLUS_A",
            diag_pivot_thresh=0,
            options=dict(SymmetricMode=True),
        )
        self.Z = np.zeros((len(loads), len(loads)))
        self.loads = loads
        self.cur = np.empty((len(a), len(loads)), dtype=np.float32)
        self.r = r
        self.kcl = 0
        for k, (src, dst) in enumerate(loads):
            rhs = np.zeros(n)
            for p, sign in [(src, 1), (dst, -1)]:
                ids = self.contact[p]
                rhs[ids] += sign / len(ids)
            v = np.zeros(n)
            v[live] = lu.solve(rhs[live])
            for j, (s, t) in enumerate(loads):
                self.Z[j, k] = v[self.contact[s]].mean() - v[self.contact[t]].mean()
            I = (v[a] - v[b]) / r
            self.kcl = max(
                self.kcl,
                np.abs(np.bincount(a, I, n) - np.bincount(b, I, n) - rhs).max(),
            )
            self.cur[:, k] = I
        if self.kcl > 1e-6 or np.max(abs(self.Z - self.Z.T)) > 1e-6:
            raise ValueError("KCL or reciprocity failure")
        self.vcur = (
            self.cur[self.nxy : self.nxy + self.nv].reshape(len(vias), 5, -1)
            if vias
            else np.empty((0, 5, len(loads)))
        )
        self.extra = self.cur[self.nxy + self.nv :]
        self.cuZ = self.Z - self.extra.T @ (
            self.extra * self.r[self.nxy + self.nv :, None]
        )

    def evaluate(self, u, c, deposit=None):
        u = np.asarray(u, dtype=float)
        I = self.cur @ u
        loss = I * I * self.r
        energy = u @ self.Z @ u
        if abs(loss.sum() - energy) > 1e-5 * max(1, energy):
            raise ValueError("power balance")
        vi = I[self.nxy : self.nxy + self.nv].reshape(-1, 5)
        vl = loss[self.nxy : self.nxy + self.nv].reshape(-1, 5)
        peak = (-1,)
        offset = 0
        for l, axis, j, i in self.meta:
            sl = slice(offset, offset + len(j))
            offset += len(j)
            if not len(j):
                continue
            cur = abs(I[sl])
            k = cur.argmax()
            J = cur[k] / (self.h * c["foil_um"][l] * 0.001)

            def loc(k):
                return (i[k] + self.x0 + 1 - 0.5 * axis) * self.h, (
                    j[k] + self.y0 + 0.5 + 0.5 * axis
                ) * self.h

            if J > peak[0]:
                peak = (J, l, *loc(k))
            if deposit is not None:
                deposit(*loc(slice(None)), loss[sl])
        if deposit is not None and len(vi):
            deposit(*np.array([v[:2] for v in self.vias]).T, vl.sum(axis=1))
        return dict(
            total_mW=energy,
            cu_mW=loss[: self.nxy + self.nv].sum(),
            via_mW=vl.sum(),
            peak=peak,
            vi=vi,
            vl=vl,
            branches=I[self.nxy + self.nv :],
        )
