"""Check the search against independent enumeration of all small paths."""

import itertools
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute.loop_search import NM, Grid, Incomplete, mm, nm, optimize, signed_sum
from kouroute.pareto_route import read_loop, size


def clear(a, b):
    return [True] * len(a)


def enumerate_front(n, target, band, closure, cap, free, legal):
    feasible = set()
    for middle in itertools.product([-1, 0, 1], repeat=n - 2):
        sequence = (0, *middle, 0)
        if sum(sequence) != target or any(
            abs(x - y) > 1 for x, y in itertools.pairwise(sequence)
        ):
            continue
        y = list(itertools.accumulate(sequence, initial=0))
        if min(y) < min(0, target) - band or max(y) > max(0, target) + band:
            continue
        if not all(
            free(i, u, v) for i, (u, v) in enumerate(itertools.pairwise(y))
        ) or not legal(y):
            continue
        length = sum(math.hypot(1, k) for k in sequence)
        # Trapezoid integral between the variable path and the fixed horizontal side.
        area = abs(closure * n - sum(y[1:-1]) - target / 2)
        if cap is None or area <= cap:
            feasible.add((round(length, 6), area))
    return sorted(
        p
        for p in feasible
        if not any(q != p and q[0] <= p[0] and q[1] <= p[1] for q in feasible)
    )


class Search(unittest.TestCase):
    def test_exhaustive(self):
        # Independent obstacle and whole-route constraints, both orientations,
        # sign changes, displaced ends, restricted bands and mirrored axes.
        for n, target, sign, swap in itertools.product(
            range(5, 10), [-1, 0, 2], [-1, 1], [False, True]
        ):
            for band, height, cap in [(1, -3, None), (2, 0, 3), (3, 4, 30)]:
                with self.subTest(n=n, target=target, sign=sign, swap=swap, band=band):
                    self.check_grid(n, target, sign, swap, band, height, cap)

    def check_grid(self, n, target, sign, swap, band, height, cap):
        shift = 100

        def place(i, j):
            pair = (shift + i * sign, 20 + j)
            return nm(pair[::-1] if swap else pair)

        def local(p):
            x, y = p[::-1] if swap else p
            return (x - shift) * sign, y - 20

        def free(i, u, v):
            return not (i == n // 2 and u == 0 and v == 0)

        def edges(a, b):
            return [free(*local(x), local(y)[1]) for x, y in zip(a, b)]

        def legal(y):
            return y[2] != 1 or y[-3] != 0

        grid = Grid(place(0, 0), place(n, target), NM, 1, band)
        fixed = signed_sum([grid.b, place(n, height), place(0, height), grid.a])
        actual = []

        def accept(path, d, area):
            if not legal([local(mm(p))[1] for p in path]):
                return False
            self.assertEqual((path[0], path[-1]), (grid.a, grid.b))
            actual.append((round(n + d * (math.sqrt(2) - 1), 6), area))
            return True

        optimize(grid, edges, fixed, accept, {}, max_area=cap)
        self.assertEqual(
            actual,
            enumerate_front(n, target, band, height, cap, free, legal),
        )

    def test_rejected_minimum_retries_same_length(self):
        grid = Grid(nm((0, 0)), nm((8, 0)), NM, 1, 1)
        seen = []

        def accept(path, d, area):
            seen.append((d, area))
            return area != 19

        optimize(grid, clear, 48 * NM**2, accept, {})
        self.assertEqual(seen, [(0, 24), (2, 19), (2, 20)])

    def test_cap_inclusive_and_equal_routes(self):
        grid = Grid(nm((0, 0)), nm((8, 0)), NM, 1, 1)
        seen = []

        def accept(path, d, area):
            seen.append((d, area))
            return len(seen) > 2

        optimize(grid, clear, 48 * NM**2, accept, {}, max_area=20)
        self.assertEqual(seen, [(2, 19), (2, 20), (2, 20)])

    def test_blocked_and_limited(self):
        grid = Grid(nm((0, 0)), nm((8, 0)), NM, 1, 2)
        stats = {}
        optimize(grid, lambda a, b: [False] * len(a), 0, self.fail, stats)
        self.assertEqual(stats["solutions"], 0)
        for budgets in [
            {"max_states": 4},
            {"max_states": 45},
            {"max_expansions": 1},
        ]:
            with self.assertRaises(Incomplete):
                optimize(grid, clear, 0, self.fail, {}, **budgets)

    def test_invalid_grid_and_spec(self):
        for end, pitch in [
            ((0, 0), NM),
            ((8, 1), 2 * NM),
            ((7, 0), 2 * NM),
            ((4, 4), NM),
            ((8, 0), 0),
        ]:
            with self.assertRaises(ValueError):
                Grid((0, 0), nm(end), pitch, 1, 1)
        for v in [-1, math.nan, math.inf, 0.0000005]:
            with self.assertRaises(ValueError):
                size(v)
        for cfg in [
            {"layer": "F.Cu", "loops": []},
            {"layer": "F.Cu", "loops": [{}, {}]},
            {},
        ]:
            with self.assertRaises(ValueError):
                read_loop(json.dumps(cfg), "GND")

    def test_preexisting_destination_is_untouched(self):
        from kouroute.cli import main

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "search.json"
            path.write_text("original")
            code = main(
                [
                    "pareto-route",
                    "unused",
                    "-c",
                    "plan",
                    "--loops",
                    "spec",
                    "--net",
                    "n",
                    "--out-dir",
                    tmp,
                ]
            )
            self.assertEqual(code, 2)
            self.assertEqual(path.read_text(), "original")


if __name__ == "__main__":
    unittest.main()
