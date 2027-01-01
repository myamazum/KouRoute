"""Route the bundled KouESC and compare three designs in a new directory."""

import argparse
from pathlib import Path

from . import compare, report, signals, verify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--replay",
        type=Path,
        help="reuse routes.txt from the documented run (digest checked)",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run without -O so the geometry assertions are enabled")
    root = args.output.resolve()
    root.mkdir(parents=True)
    path, meta, trunks = signals.route(root, args.replay)
    compare.run(path, root, meta, trunks)
    verify.verify(root, meta, trunks)
    report.render(root)
    print("PASS: see", root / "verified.json")


if __name__ == "__main__":
    main()
