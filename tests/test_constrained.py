"""Small analytical and regression fixtures for the all-state constraint solver."""

import sys, unittest, json
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute.current.heat import Heat
from kouroute.current.mesh import Network
from kouroute.current.constraints import power_basis, temperature_basis, assess
from examples.kouesc_hard.pareto.constrained import pareto, capacity
from examples.kouesc_hard.pareto.shunts import OLD, NEW, detour, SENSE
from kouroute.board import Track
from types import SimpleNamespace
from test_current import rect, C


class Check(unittest.TestCase):
    def setUp(self):
        self.v = dict(peak_A=4, max_span_mV=5, max_loss_mW=20, via_rise_K=20)
        self.state = dict(motors=4, cu_W=8, mean_cu_mV=200, max_rise_K=20)

    def test_limit_is_inclusive(self):
        self.assertTrue(assess([self.v], [self.state], C)["feasible"])

    def test_local_failures(self):
        for key in self.v:
            bad = {**self.v, key: self.v[key] + 0.001}
            a = assess([self.v.copy(), bad], [self.state], C)
            self.assertFalse(a["feasible"])
            self.assertEqual(a["violating_vias"], 1)
            self.assertEqual(bad["violations"], key)
            self.assertEqual(a["violations"][key], 1)

    def test_state_failures(self):
        for key in ["mean_cu_mV", "max_rise_K"]:
            a = assess(
                [self.v], [self.state, {**self.state, key: self.state[key] + 1}], C
            )
            self.assertFalse(a["feasible"])
            self.assertEqual(a["violations"][key], 1)

    def test_invalid(self):
        for r in [0, -1, float("nan"), float("inf")]:
            with self.assertRaises(ValueError):
                assess([self.v], [self.state], dict(C, via_limit_A=r))
        with self.assertRaises(ValueError):
            assess([dict(self.v, peak_A=float("nan"))], [self.state], C)

    def test_empty(self):
        self.assertEqual(pareto([dict(feasible=False)]), [])
        with self.assertRaises(ValueError):
            assess([], [self.state], C)

    def test_reject_before_dominance(self):
        def item(k, l, a, p, ok):
            return dict(name=k, length_mm=l, area_mm2=a, mean_W=p, feasible=ok)

        a = [
            item("bad", 1, 1, 1, False),
            item("a", 2, 2, 3, True),
            item("b", 3, 2, 2, True),
            item("c", 4, 4, 4, True),
        ]
        self.assertEqual(pareto(a), ["a", "b"])

    def test_scaling(self):
        m = assess([self.v], [self.state], C)["maxima"]
        for key in m:
            val, why = capacity({**m, key: m[key] * 4}, C)
            self.assertEqual(why, key)
            self.assertEqual(
                val, 5 if key in ("max_loss_mW", "max_rise_K", "via_rise_K") else 2.5
            )

    def test_sense(self):
        self.assertEqual((NEW[0], NEW[-1]), (OLD[0], OLD[-1]))
        g = SimpleNamespace(
            tracks=[Track(SENSE, [x, y], 0.1, "In2.Cu") for x, y in zip(OLD, OLD[1:])]
        )
        detour(g)
        self.assertEqual(g.tracks, [])
        with self.assertRaises(ValueError):
            detour(g)

    def test_field_superposition(self):
        # Includes shared current, cancellation, an actual barrel, and both signs of the cross term.
        g = dict(
            pads={
                "a": [0, rect(0.1, 0.1, 0.1, 0.8), 0, 0],
                "b": [5, rect(3, 0.1, 0.8, 0.8), 0, 0],
                "c": [0, rect(1.8, 0.1, 0.1, 0.8), 0, 0],
            },
            tracks=[(0, rect(0.1, 0.1, 3.7, 0.8))],
            vias=[[3.4, 0.5, 0.2, 0.45]],
            zones=[],
        )
        b = dict(nets={"X": g}, outline=rect(0, 0, 4, 1), thickness_mm=0.8)
        z = Network(
            b, ["X"], {p: [p] for p in "abc"}, [("a", "b"), ("c", "b")], 0.05, C
        )
        heat = Heat(b)
        U = np.array([[1.0, 0], [0.0, 1], [1.0, 1], [1.0, -1], [0.0, 0]])
        columns, q = zip(*power_basis(z, heat, U))
        self.assertEqual(len(q), 3)
        T = temperature_basis(heat, np.stack(q)[:, heat.inside.ravel()], 0.01, 60)
        expected = np.stack(columns, axis=1) @ T
        for u, row in zip(U, expected):
            heat.q.fill(0)
            z.evaluate(u, C, heat.deposit)
            np.testing.assert_allclose(
                heat.solve(0.01, 60)[heat.inside], row, atol=1e-8
            )


if __name__ == "__main__":
    unittest.main()
