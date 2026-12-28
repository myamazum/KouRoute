"""Local integration test with a two-sheet KiCad project and private libraries."""
import json
import shutil
import sys
from pathlib import Path

from run_pipeline import ROOT, require, run


def main(dest):
    dest.mkdir(parents=True, exist_ok=False)
    example = ROOT / "examples" / "pipeline" / "hierarchy"
    src = dest / "source"
    shutil.copytree(example, src)
    source, cfg = src / "loop.kicad_pcb", src / "loop.json"
    child = Path("parts/test.kicad_sch")
    # An unrelated document in the source directory must never get published.
    (src / "unrelated.txt").write_text("not a component of this design")
    original = {p.relative_to(src): p.read_bytes() for p in src.rglob("*") if p.is_file()}
    report = run(source, cfg, dest / "route", ["--with-schematic"])
    chosen = dest / "route" / "selected" / source.name
    require(report["selected"] == "krt" and chosen.is_file(), "KRT candidate missing")
    require(report["before"]["unconnected"] == 1 and report["before"]["parity"] == 0, "bad input")
    require(report["erc"] == {"sheets": 2, "errors": 0, "warnings": 0, "exclusions": 0}, "ERC")
    require(all((src / key).read_bytes() == data for key, data in original.items()), "input changed")
    for name in [child, "loop.kicad_pro", "loop.kicad_sch", "local.pretty/Land.kicad_mod",
                 "local.kicad_sym", "fp-lib-table", "sym-lib-table"]:
        require((chosen.parent / name).read_bytes() == original[Path(name)], "project sidecar mismatch")
    require(not (chosen.parent / "unrelated.txt").exists(), "unexpected file")
    recheck = run(source, cfg, dest / "review", ["--with-schematic", "--check-board", chosen])
    require(recheck["stages"][0]["drc"]["parity"] == 0, "parity recheck")
    # Exercise the selected project independently, with the original source out of reach.
    src.rename(dest / "saved_input")
    verify = run(chosen, dest / "saved_input" / "loop.json", dest / "standalone",
                 ["--with-schematic", "--prepare-only"])
    require(verify["before"]["unconnected"] == verify["before"]["parity"] == 0, "standalone project")
    (dest / "saved_input").rename(src)
    sch = original[child].decode()
    (src / child).write_text(sch.replace('(label "SIG"', '(label "OTHER"'))
    result = run(source, cfg, dest / "net_name", ["--with-schematic", "--prepare-only"], 2)
    require(result["before"]["parity"] == 2 and result["before"]["routing_errors"] == 0, "missed net mismatch")
    (src / child).write_text(sch[:sch.index("  (wire ")] + sch[sch.index("  (label "):])
    result = run(source, cfg, dest / "no_wire", ["--with-schematic", "--prepare-only"], 2)
    require(result["erc"]["errors"] == 3, "missed ERC errors")
    # KiCad omits ignored checks, even when --severity-all is used.
    project = source.with_suffix(".kicad_pro")
    rules = json.loads(project.read_text())
    rules["erc"] = {"rule_severities": {"pin_not_connected": "ignore", "label_dangling": "ignore"}}
    project.write_text(json.dumps(rules))
    result = run(source, cfg, dest / "ignored_erc", ["--with-schematic", "--prepare-only"], 2)
    require("critical ERC checks disabled" in result["error"], "ignored ERC checks went undetected")
    project.write_bytes(original[Path(project.name)])
    (src / child).unlink()
    result = run(source, cfg, dest / "missing_sheet", ["--with-schematic", "--prepare-only"], 2)
    require("missing project input" in result["error"], "missing child not detected")
    (src / child).write_bytes(original[child])
    # Check a custom width rule against the actual 0.20 mm routed track. The
    # reviewed board has no rule file, so the source project's rule must apply.
    dru = source.with_suffix(".kicad_dru")
    rule = '(version 1)\n(rule "project minimum" (constraint track_width (min 0.4mm)))\n'
    dru.write_text(rule)
    result = run(source, cfg, dest / "custom_width", ["--with-schematic", "--check-board", chosen], 1)
    review = dest / "custom_width" / "review"
    require((review / dru.name).read_bytes() == dru.read_bytes(), "custom rule file not preserved")
    require(result["stages"][0]["drc"]["routing_errors"] == 1, "missed custom width rule")
    violations = json.loads((review / "drc.json").read_text())["violations"]
    require(any(v["type"] == "track_width" and "project minimum" in v["description"] for v in violations),
            "expected a width error from the custom rule")
    # A malformed extra top-level form silently invalidates even the preceding
    # valid rule in KiCad 10.0.8. Reject unsupported forms before running DRC.
    dru.write_text(rule + "(invalid foo)\n")
    result = run(source, cfg, dest / "invalid_rules", ["--prepare-only"], 2)
    require("loop.kicad_dru" in result["error"], "malformed custom rules went undetected")
    print("PASS hierarchy", flush=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python tests/run_project.py NEW_DIRECTORY")
    main(Path(sys.argv[1]).resolve())
