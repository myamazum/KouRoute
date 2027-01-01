"""Independent checks of the vector bounds, including shared and reversed legs."""

import itertools
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kouroute.joint_search import optimize_joint
from kouroute.loop_search import Grid, Incomplete, NM, nm


def clear(a, b):
    return [True] * len(a)


def offsets(n):
    for middle in itertools.product((-1, 0, 1), repeat=n - 2):
        s = (0, *middle, 0)
        y = tuple(itertools.accumulate(s, initial=0))
        if (
            y[-1]
            or max(map(abs, y)) > 1
            or any(abs(a - b) > 1 for a, b in itertools.pairwise(s))
        ):
            continue
        yield y, sum(map(abs, s))


class Joint(unittest.TestCase):
    def test_oracle(self):
        rng = random.Random(917)
        # y(x) with zero endpoints has signed cross sum -2 integral y dx.
        # Compare against direct trapezoids, without the DP or grid generator.
        for trial in range(72):
            n = 5 + trial % 3
            count = 1 + trial % 4
            signs = [
                [rng.choice((-1, 1)), rng.choice((-1, 0, 1))] for _ in range(count)
            ]
            fixed = [rng.randrange(-6, 7) for _ in signs]
            caps = [rng.choice((None, 2, 4, 8)) for _ in signs]
            grid = Grid((0, 0), nm((n, 0)), NM, 1, 1)

            def legal(a, b):
                return (
                    all(x - y < 2 for x, y in zip(a, b))
                    and a[2] + b[3] != (trial % 3) - 1
                )

            expected = set()
            for (a, da), (b, db) in itertools.product(offsets(n), repeat=2):
                if not legal(a, b):
                    continue
                areas = tuple(
                    abs(c - i * sum(a) - j * sum(b)) for c, (i, j) in zip(fixed, signs)
                )
                if all(limit is None or v <= limit for limit, v in zip(caps, areas)):
                    expected.add((da + db, *areas))
            front = sorted(
                p
                for p in expected
                if not any(
                    p != q and all(x <= y for x, y in zip(q, p)) for q in expected
                )
            )
            actual = []

            def accept(paths, d, areas):
                if not legal(*[[y // NM for x, y in path] for path in paths]):
                    return False
                actual.append((d, *areas))
                return True

            optimize_joint(
                [grid] * 2,
                [clear] * 2,
                [v * 2 * NM**2 for v in fixed],
                signs,
                caps,
                accept,
                {},
            )
            self.assertEqual(actual, front, trial)

    def test_equal_scores_after_rejection(self):
        grid = Grid((0, 0), nm((5, 0)), NM, 1, 1)
        calls = []

        def check(paths, d, areas):
            calls.append(d)
            return len(calls) == 3

        optimize_joint([grid], [clear], [0, 0], [[1], [-1]], [None, None], check, {})
        self.assertEqual(calls, [0, 2, 2])

    def test_stop_only_after_first_accepted_solution(self):
        grid = Grid((0, 0), nm((7, 0)), NM, 1, 1)
        calls, stats = [], {}

        def accept(paths, d, areas):
            calls.append(d)
            return len(calls) >= 2

        optimize_joint(
            [grid], [clear], [20 * NM**2], [[1]], [10], accept,
            stats, first_feasible=True,
        )
        self.assertEqual(calls, [0, 2])
        self.assertEqual(stats["solutions"], 1)

    def test_limits_and_no_path(self):
        g = Grid((0, 0), nm((7, 0)), NM, 1, 1)
        for bounds in (dict(max_states=1), dict(max_expansions=1)):
            with self.assertRaises(Incomplete):
                optimize_joint(
                    [g, g], [clear] * 2, [0], [[1, -1]], [None], self.fail, {}, **bounds
                )
        stats = {}
        optimize_joint(
            [g, g],
            [clear, lambda a, b: [False] * len(a)],
            [0],
            [[1, -1]],
            [None],
            self.fail,
            stats,
        )
        self.assertEqual(stats["solutions"], 0)
        other = Grid((0, 0), nm((7, 0)), NM // 2, 1, 1)
        with self.assertRaises(ValueError):
            optimize_joint(
                [g, other], [clear] * 2, [0], [[1, 1]], [None], self.fail, {}
            )


if __name__ == "__main__":
    unittest.main()
