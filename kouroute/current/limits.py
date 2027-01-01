"""Bounds for ideally replicated barrels at unchanged injection and layer currents."""

import math
import numpy as np


def required(span_mV, p_mW, c):
    factor = max(span_mV / c["via_drop_mV"], math.sqrt(p_mW / c["barrel_loss_mW"]))
    return max(1, math.ceil(factor)), max(1, math.ceil(factor * c["share_factor"]))


def envelope(z, U, labels, c, name):
    if not z.vias:
        return
    vi = (U @ z.vcur.reshape(-1, len(z.Z)).T).reshape(len(U), len(z.vias), 5)
    r = z.r[z.nxy : z.nxy + z.nv].reshape(-1, 5)
    loss = (vi**2 * r).sum(axis=2)
    pot = np.cumsum(vi * r, axis=2)
    span = np.maximum(0, pot.max(axis=2)) - np.minimum(0, pot.min(axis=2))
    amps = np.max(abs(vi), axis=2)
    for k, (x, y, d, w, n) in enumerate(z.vias):
        q = loss[:, k].argmax()
        s = span[:, k].argmax()
        i, j = required(span[s, k], loss[q, k], c)
        yield dict(
            board=name,
            net=n,
            x_mm=x,
            y_mm=y,
            peak_A=amps[:, k].max(),
            max_loss_mW=loss[q, k],
            max_span_mV=span[s, k],
            state_loss=labels[q],
            state_span=labels[s],
            limit_exceeded=i > 1,
            n_equal_at_same_load=i,
            n_skew_at_same_load=j,
        )
