# Copyright (c) 2026 Mitsuhiro Yamazumi
# SPDX-License-Identifier: MIT
"""Keep the stock CLI's intermediate files private and never replace existing outputs."""
import os
import shutil
from contextlib import ExitStack
from pathlib import Path

from .board import BoardError
from .sexpr import parse, quote


def fresh(path, suffix):
    if path.suffix.lower() != suffix:
        raise BoardError(f"expected a {suffix} output file: {path}")
    if os.path.lexists(path):  # includes broken symlinks
        raise BoardError(f"choose a new output path, already exists: {path}")
    return path


def route_paths(source, output, directory):
    pcb = fresh(Path(os.path.abspath(output or source.with_name(source.stem + "_routed.kicad_pcb"))), ".kicad_pcb")
    work = Path(os.path.abspath(directory or pcb.with_name(pcb.stem + "_kouroute")))
    if os.path.lexists(work):
        raise BoardError(f"choose a new work directory, already exists: {work}")
    stem = str(pcb.with_suffix(""))
    targets = [pcb] + [Path(stem + ext) for ext in
                       (".kicad_pro", ".kicad_dru", ".kicad_prl", "_result.json", "_drc.json", ".svg")]
    for path in targets[1:]:
        fresh(path, path.suffix)
    # A new work directory can still alias the output via a symlink in a parent.
    base = Path(os.path.realpath(work))
    for path in targets:
        target = Path(os.path.realpath(path))
        if base == target or base in target.parents or target in base.parents:
            raise BoardError("keep the final output and work directory separate")
    return pcb, work


def stage_libraries(project, temporary):
    """Keep footprint URIs relative to the real project when checking a temporary PCB."""
    table = project / "fp-lib-table"
    if not table.is_file():
        return
    text = table.read_text(encoding="utf-8-sig")
    try:
        libraries = parse(text).all("lib")
    except (ValueError, IndexError) as e:
        raise BoardError(f"cannot parse {table}: {e}") from e
    # Work backwards so replacing a URI cannot invalidate the next node's offsets.
    for lib in reversed(libraries):
        node, uri = lib.get("uri"), lib.val("uri")
        if not isinstance(uri, str) or not uri:
            raise BoardError(f"missing footprint library URI in {table}")
        if uri.startswith("${KIPRJMOD}/"):
            uri = uri[len("${KIPRJMOD}/"):]
        elif "$" in uri or ":" in uri or Path(uri).is_absolute():
            continue
        location = quote((project / uri).as_posix())
        text = text[:node.start] + f"(uri {location})" + text[node.end:]
    (temporary / table.name).write_text(text, encoding="utf-8")


def publish(files):
    """Use exclusive creation even if an output appeared while the router was running."""
    with ExitStack() as rollback:
        for source, target in files:
            target.parent.mkdir(parents=True, exist_ok=True)
            with source.open("rb") as src, target.open("xb") as dst:
                rollback.callback(target.unlink, missing_ok=True)
                shutil.copyfileobj(src, dst)
        rollback.pop_all()
