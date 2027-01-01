"""DC and local steady-state thermal constraints for the modelled via population."""

import json, math
import numpy as np
from scipy.sparse.linalg import splu
from .heat import Heat


def edge_bins(z, heat):
    # Same locations as Network.evaluate. The last four input resistors are excluded.
    def cell(x, y):
        j = (y / heat.step).astype(int) - heat.top
        i = (x / heat.step).astype(int) - heat.left
        return np.ravel_multi_index((j, i), heat.q.shape)

    loc = [
        cell((i + z.x0 + 1 - 0.5 * axis) * z.h, (j + z.y0 + 0.5 + 0.5 * axis) * z.h)
        for _, axis, j, i in z.meta
    ]
    if z.vias:
        loc.append(np.repeat(cell(*np.array([v[:2] for v in z.vias]).T), 5))
    return np.concatenate(loc)


def power_basis(z, heat, U):
    """Deposit R*I^2 including pair terms. No pair term for disjoint excitations."""
    indices = edge_bins(z, heat)
    count = z.nxy + z.nv
    if len(indices) != count:
        raise ValueError("edge bin count")
    cur = np.ascontiguousarray(z.cur[:count].T, dtype=float)
    r = z.r[:count] * 0.001
    for i, x in enumerate(cur):
        for j in range(i + 1):
            coeff = U[:, i] * U[:, j]
            if not coeff.any():
                continue
            w = r * x * cur[j] * (1 if i == j else 2)
            yield coeff, np.bincount(indices, w, minlength=heat.q.size)


def temperature_basis(plate, power, sheet, h):
    op, leak = plate.operator(sheet, h)
    lu = splu(op.tocsc(), permc_spec="MMD_AT_PLUS_A")
    T = np.stack([lu.solve(v) for v in power])
    if not np.allclose(T.sum(axis=1) * leak, power.sum(axis=1), atol=1e-8, rtol=1e-7):
        raise ValueError("basis heat balance")
    return T


def assess(rows, states, c):
    if not rows or not states:
        raise ValueError("empty sweep")
    checks = {
        "peak_A": "via_limit_A",
        "max_span_mV": "via_drop_mV",
        "max_loss_mW": "barrel_loss_mW",
        "via_rise_K": "rise_K",
    }
    board = {"mean_cu_mV": "loop_drop_mV", "max_rise_K": "rise_K"}
    counts = {}
    maxima = {}
    for limits, records in [(checks, rows), (board, states)]:
        for key, limit in limits.items():
            val = c[limit]
            if not math.isfinite(val) or val <= 0:
                raise ValueError(limit)
            values = np.array([r[key] for r in records])
            if not np.all(np.isfinite(values)) or np.min(values) < 0:
                raise ValueError(key)
            maxima[key] = float(values.max())
            counts[key] = int((values > val).sum())
    for r in rows:
        r["violations"] = " ".join(k for k, v in checks.items() if r[k] > c[v])
    return dict(
        feasible=not any(counts.values()),
        maxima=maxima,
        violations=counts,
        vias=len(rows),
        violating_vias=sum(bool(r["violations"]) for r in rows),
        states=len(states),
        mean_W=float(np.mean([r["cu_W"] for r in states if r["motors"] == 4])),
    )


def sweep(b, nets, charges, c, bounds, states, therm, out, write):
    plate = Heat(b)
    mask = plate.inside.ravel()
    vectors = {}
    for k, z in nets.items():
        for col, q in power_basis(z, plate, charges(k)):
            if abs(q[~mask]).sum() > 1e-8:
                raise ValueError("clipped source")
            key = np.packbits(col).tobytes()
            if key not in vectors:
                vectors[key] = (col, np.zeros(mask.sum()))
            vectors[key][1][:] += q[mask] * c["test_A"] ** 2
    cols, Q = zip(*vectors.values())
    X = np.stack(cols, axis=1).astype(float)
    Q = np.stack(Q)
    if not np.allclose(
        X @ Q.sum(axis=1), [s["cu_W"] for s in states], rtol=1e-5, atol=1e-7
    ):
        raise ValueError("state power mismatch")
    # Each scenario includes the local temperature field of every conducting net.
    h = max(c["h_W_m2K"])
    T = temperature_basis(plate, Q, c["sheet_W_K"], h)
    idx = np.full(plate.q.shape, -1)
    idx[plate.inside] = np.arange(mask.sum())
    points = [
        idx[
            int(r["y_mm"] / plate.step) - plate.top,
            int(r["x_mm"] / plate.step) - plate.left,
        ]
        for r in bounds
    ]
    if not points or min(points) < 0:
        raise ValueError("via outside board")
    via = X @ T[:, points]
    local = []
    for j, r in enumerate(bounds):
        i = int(via[:, j].argmax())
        local.append(
            dict(
                net=r["net"],
                x_mm=r["x_mm"],
                y_mm=r["y_mm"],
                peak_A=r["peak_A"],
                max_span_mV=r["max_span_mV"],
                max_loss_mW=r["max_loss_mW"],
                via_rise_K=float(via[i, j]),
                hottest_state=states[i]["state"],
                h=h,
            )
        )
    # Keep dense state x cell matrices bounded.
    worst = np.full(T.shape[1], -np.inf)
    for start in range(0, len(states), 32):
        field = X[start : start + 32] @ T
        worst = np.maximum(worst, field.max(axis=0))
        for i, row in enumerate(field, start):
            states[i].update(
                max_rise_K=float(row.max()), max_via_rise_K=float(via[i].max()), h=h
            )
    compare = {
        r["state"]: r["max_K"]
        for r in therm
        if r["h"] == h and r["sheet"] == c["sheet_W_K"]
    }
    if any(
        not math.isclose(s["max_rise_K"], compare[s["state"]], rel_tol=1e-6)
        for s in states
        if s["state"] in compare
    ):
        raise ValueError("direct thermal solve disagrees")
    field = np.full(plate.q.shape, np.nan)
    field[plate.inside] = worst
    np.savez_compressed(
        out / "thermal_envelope.npz",
        rise=field,
        step=plate.step,
        origin=[plate.left * plate.step, plate.top * plate.step],
    )
    result = assess(local, states, c)
    result.update(h=h, area_mm2=float(plate.area), basis=len(Q), limits=c)
    write(out / "via_constraints.csv", local)
    (out / "constraints.json").write_text(json.dumps(result, indent=2, allow_nan=False))
