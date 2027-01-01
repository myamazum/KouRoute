"""Independent copper loss audit of a saved KouESC layout."""

import argparse, gzip, json, os, subprocess, shutil
from pathlib import Path
from kouroute import drc
from .run import analyze

DEFAULT = Path(__file__).with_name("config.json")


def extract(board, output):
    subprocess.run(
        [
            os.environ.get("KICAD_PYTHON", "/usr/bin/python3"),
            str(Path(__file__).with_name("extract.py")),
            str(board),
            str(output),
        ],
        check=True,
    )
    with gzip.open(output) as f:
        return json.load(f)


def audit(
    source,
    dest,
    config=DEFAULT,
    uniform=False,
    plane=0.05,
    fine=0.025,
    all_states=False,
):
    dest.mkdir(parents=True)
    board = dest / "checked.kicad_pcb"
    pro = source.with_suffix(".kicad_pro")
    if source.with_suffix(".kicad_dru").exists():
        raise ValueError("custom rules not supported by this example")
    shutil.copy(source, board)
    shutil.copy(pro, board.with_suffix(".kicad_pro"))
    report = dest / "drc.json"
    result = drc.summary(drc.KiCad().check(str(board), str(report), save=True))
    shutil.copy(pro, board.with_suffix(".kicad_pro"))
    if any(result[k] for k in ("unconnected", "routing_errors", "other_errors")) or any(
        i.get("excluded") for i in json.loads(report.read_text())["violations"]
    ):
        raise ValueError(result)
    b = extract(board, dest / "geometry.json.gz")
    opt = argparse.Namespace(
        config=str(config),
        out=str(dest),
        uniform=uniform,
        plane=plane,
        fine=fine,
        all_states=all_states,
    )
    analyze(opt, {"checked": b})
    print("MODEL_ONLY", dest, result)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("board", type=Path)
    p.add_argument("--out-dir", required=True, type=Path)
    p.add_argument("--config", type=Path, default=DEFAULT)
    p.add_argument("--uniform", action="store_true")
    p.add_argument("--plane", type=float, default=0.05)
    p.add_argument("--fine", type=float, default=0.025)
    p.add_argument("--all-states", action="store_true")
    a = p.parse_args()
    audit(
        a.board.resolve(), a.out_dir, a.config, a.uniform, a.plane, a.fine, a.all_states
    )


if __name__ == "__main__":
    main()
