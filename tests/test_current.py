"""Analytic DC checks and finite three-objective search against exhaustive enumeration."""

import sys, itertools, random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute.current.front import Point, frontier, product_front
from examples.kouesc_hard.pareto.arrays import via_sites
import shapely as s
import unittest, json
import numpy as np
from kouroute.current.mesh import Network, barrel, rho, raster
from kouroute.current.run import scenarios, counts
from kouroute.current.heat import Heat
from kouroute.current.limits import required, envelope

C = json.loads((ROOT / "kouroute/current/config.json").read_text())


def rect(x, y, w, h):
    return [[[[x, y], [x + w, y], [x + w, y + h], [x, y + h]]]]


def network_fixture(g):
    return Network(
        dict(nets={"X": g}, thickness_mm=0.8),
        ["X"],
        {"a": ["a"], "b": ["b"]},
        [("a", "b")],
        0.05,
        C,
    )


class Analytic(unittest.TestCase):
    def test_foil(self):
        g = dict(
            pads={
                "a": [0, rect(0, 0, 0.05, 1), 0, 0],
                "b": [0, rect(4, 0, 0.05, 1), 0, 0],
            },
            tracks=[(0, rect(0, 0, 4.05, 1))],
            vias=[],
            zones=[],
        )
        a = network_fixture(g)
        self.assertAlmostEqual(a.Z.item(), 4 * rho(C) / 0.035, places=8)
        self.assertAlmostEqual(a.evaluate([2], C)["cu_mW"], 4 * a.Z.item(), places=5)
        g["tracks"] = []
        with self.assertRaisesRegex(ValueError, "unconnected"):
            network_fixture(g)

    def test_equal_vias(self):
        g = dict(
            pads={"a": [0, rect(0, 0, 3, 1), 0, 0], "b": [5, rect(0, 0, 3, 1), 0, 0]},
            tracks=[],
            vias=[],
            zones=[],
        )
        for n in range(1, 4):
            g["vias"].append([n - 0.5, 0.5, 0.2, 0.45])
            a = network_fixture(g)
            self.assertAlmostEqual(
                a.Z.item(), rho(C) * 0.8 / barrel(0.2, C) / n, places=9
            )
            self.assertTrue(np.allclose(a.vcur, 1 / n))
            self.assertEqual(len(list(envelope(a, np.array([[10]]), ["x"], C, "s"))), n)

    def test_unequal_vias(self):
        g = dict(
            pads={"a": [0, rect(0, 0, 3, 1), 0, 0], "b": [5, rect(0, 0, 3, 1), 0, 0]},
            tracks=[],
            vias=[[0.5, 0.5, 0.2, 0.45], [2.5, 0.5, 0.3, 0.5]],
            zones=[],
        )
        a = network_fixture(g)
        self.assertAlmostEqual(
            a.vcur[0, 0, 0] / a.vcur[1, 0, 0], barrel(0.2, C) / barrel(0.3, C), places=6
        )

    def test_sizing(self):
        for i in (1, 10, 40):
            x = counts(i, 0.2, 0.8, C)
            r = x["barrel_mohm"]
            self.assertEqual(
                required(i * r, i * i * r, C), (x["n_ideal"], x["n_imbalance"])
            )
            self.assertLessEqual(i**2 * r / x["n_ideal"] ** 2, C["barrel_loss_mW"])

    def test_hole(self):
        self.assertEqual(
            sum(
                e - i
                for j, i, e in raster([rect(0, 0, 3, 3)[0] + rect(1, 1, 1, 1)[0]], 0.1)
            ),
            800,
        )

    def test_heat(self):
        h = Heat({"outline": rect(0, 0, 10, 10)})
        h.q.fill(0.01 / h.q.size)
        self.assertTrue(np.allclose(h.solve(0.01, 10), 5.0))

    def test_cases(self):
        s = scenarios()
        self.assertEqual(len({tuple(q) for q in s}), 1320)
        self.assertTrue(all(a[0] == b[0] and a != b for q in s for a, b in q))


class Optimization(unittest.TestCase):
    def test_trunk_gap_and_width(self):
        from kouroute.current.run import trunks
        from kouroute.current.model import PH, pins

        b = {"nets": {}, "trunks": []}
        for p in PH:
            n = "/Cell_M" + p[0] + "/PH_" + p[-1]
            _, q, _, tp = pins(p)
            b["nets"][n] = {
                "pads": {q + ".9": [0, None, [0, 0]], tp + ".1": [0, None, [2, 0]]}
            }
            b["trunks"].extend([[n, 0, 2, [0, 0], [1, 0]], [n, 0, 2, [2, 0], [1, 0]]])
        self.assertEqual(set(trunks(b).values()), {2})
        b["trunks"][-1][2] = 1.9
        with self.assertRaises(ValueError):
            trunks(b)
        b["trunks"].pop()
        with self.assertRaises(ValueError):
            trunks(b)

    def test_coupled_plane(self):
        g = dict(
            pads={
                "a": [0, rect(0, 0, 0.05, 1), 0, 0],
                "b": [0, rect(4, 0, 0.05, 1), 0, 0],
                "c": [0, rect(2, 0, 0.05, 1), 0, 0],
            },
            tracks=[(0, rect(0, 0, 4.05, 1))],
            vias=[],
            zones=[],
        )
        net = Network(
            dict(nets={"X": g}, thickness_mm=0.8),
            ["X"],
            {p: [p] for p in "abc"},
            [("a", "b"), ("a", "c")],
            0.05,
            C,
        )
        # The first two squares carry 2 A, the other two carry 1 A.
        self.assertAlmostEqual(
            net.evaluate([1, 1], C)["cu_mW"], 10 * rho(C) / 0.035, places=5
        )

    def test_exhaustive(self):
        rng = random.Random(413)
        for _ in range(25):
            groups = [
                [Point(*(rng.randrange(8) for _ in range(3)), (i,)) for i in range(3)]
                for j in range(4)
            ]
            result = product_front(Point(0, 0, 0, ()), groups)
            all_points = {
                tuple(map(sum, zip(*(p[:3] for p in row))))
                for row in itertools.product(*groups)
            }
            expected = {
                p
                for p in all_points
                if not any(
                    q != p and all(a <= b for a, b in zip(q, p)) for q in all_points
                )
            }
            self.assertEqual([p[:3] for p in result], sorted(expected))

    def test_conflicting_objectives(self):
        items = [Point(1, 1, 3, ("a",)), Point(2, 2, 2, ("b",)), Point(3, 3, 4, ("c",))]
        self.assertEqual(frontier(items), items[:2])
        with self.assertRaises(ValueError):
            product_front(items[0], [[]])

    def test_sites(self):
        region = s.box(0, 0, 2, 2)
        v = via_sites(region, [(s.Point(1, 1), 0.5)], [(0.15, 0.15)], 8, False)
        self.assertEqual(len(v), 8)
        self.assertTrue(all(s.Point(p).distance(s.Point(1, 1)) >= 0.5 for p in v))
        self.assertTrue(
            all(
                np.linalg.norm(np.subtract(p, q)) >= 0.48 - 1e-9
                for p, q in itertools.combinations(v + [(0.15, 0.15)], 2)
            )
        )


if __name__ == "__main__":
    unittest.main()
