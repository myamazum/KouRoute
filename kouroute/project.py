"""Explicit, project-local inputs for KiCad schematic and PCB checks."""
import re
from pathlib import Path

from . import drc, plan
from .sexpr import Node, parse


def validate_settings(path):
    """A stray JSON object must not silently select default board rules."""
    if path.is_symlink():
        raise ValueError(f"ambiguous project path: {path.name}")
    data = plan.read_json(path)
    try:
        rules = data["board"]["design_settings"]["rules"]
        classes = data["net_settings"]["classes"]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"missing board rules or net classes in {path.name}") from exc
    if not isinstance(rules, dict) or not isinstance(classes, list):
        raise ValueError(f"invalid board rules or net classes in {path.name}")
    names = set()
    for entry in classes:
        name = entry.get("name") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not name or name in names:
            raise ValueError(f"missing or duplicate net class name in {path.name}")
        names.add(name)
    if "Default" not in names:
        raise ValueError(f"missing Default net class in {path.name}")


def validate_rules(source):
    """Catch structural errors that can make KiCad silently drop all custom rules.

    KiCad remains responsible for the expressions, constraint names and values.
    A .kicad_dru is a sequence of forms, not one top-level s-expression.
    """
    path = source.with_suffix(".kicad_dru")
    if path.is_symlink():
        raise ValueError(f"ambiguous project path: {path.name}")
    if not path.exists():
        return
    text = path.read_text(encoding="utf-8-sig")
    # Keep quoted strings intact, including '#' in a rule name or net pattern.
    text = re.sub(r'"(?:[^"\\]|\\.)*"|#[^\n]*', lambda m: "" if m[0].startswith("#") else m[0], text)
    try:
        forms = parse("(rules\n" + text + "\n)")[1:]
    except (IndexError, ValueError) as exc:
        raise ValueError(f"cannot parse {path.name}: {exc}") from exc
    if not forms or forms[0] != ["version", "1"]:
        raise ValueError(f"expected (version 1) in {path.name}")
    for rule in forms[1:]:
        if (not isinstance(rule, Node) or len(rule) < 3 or rule[0] != "rule"
                or not isinstance(rule[1], str) or not rule[1] or not rule.all("constraint")
                or any(not isinstance(field, Node) or len(field) < 2
                       or field[0] not in ("condition", "constraint", "layer", "severity")
                       for field in rule[2:])):
            raise ValueError(f"malformed or unsupported rule in {path.name}")


def _local(root, value, parent, suffixes):
    if not isinstance(value, str) or not value:
        raise ValueError("invalid project reference")
    value = value.replace("\\", "/")
    marker = "${KIPRJMOD}/"
    if value.startswith(marker):
        value, parent = value[len(marker):], root
    if not value or "$" in value or Path(value).is_absolute() or ":" in value:
        raise ValueError(f"expected a project-relative path: {value}")
    path = parent / value
    if ".." in path.parts or not path.is_relative_to(root):
        raise ValueError(f"outside the project: {value}")
    if any(node.is_symlink() for node in [path, *path.parents] if node.is_relative_to(root)):
        raise ValueError(f"ambiguous project path: {value}")
    if path.suffix.lower() not in suffixes:
        raise ValueError(f"unsupported project file: {value}")
    if not path.exists():
        raise ValueError(f"missing project input: {value}")
    return path


def _read(path, kind):
    try:
        forms = parse("(document\n" + path.read_text(encoding="utf-8-sig") + "\n)")
    except (IndexError, ValueError) as exc:
        raise ValueError(f"cannot parse {path.name}: {exc}") from exc
    if len(forms) != 2 or not isinstance(forms[1], Node) or forms[1][:1] != [kind]:
        raise ValueError(f"expected {kind} in {path.name}")
    return forms[1]


def _hierarchy(schematic, add):
    """Parse each unique sheet once, retaining every use of a repeated sheet."""
    visiting, pages = set(), {}

    def visit(path):
        if path in visiting:
            raise ValueError(f"cyclic schematic: {path.name}")
        if path in pages:
            return pages[path]
        add(path)
        visiting.add(path)
        page = _read(path, "kicad_sch")
        uid = page.val("uuid")
        if not isinstance(uid, str) or not uid:
            raise ValueError(f"missing schematic UUID in {path.name}")
        children = {}
        for child in page.all("sheet"):
            refs = [p[2] for p in child.all("property") if len(p) > 2 and isinstance(p[1], str)
                    and p[1].lower() in ("sheetfile", "sheet file")]
            if len(refs) != 1:
                raise ValueError(f"expected one Sheetfile in {path.name}")
            key = child.val("uuid")
            if not isinstance(key, str) or not key or key in children:
                raise ValueError(f"missing or duplicate sheet UUID in {path.name}")
            child_file = _local(schematic.parent, refs[0], path.parent, {".kicad_sch"})
            children[key] = visit(child_file)[1]
        visiting.remove(path)
        pages[path] = uid, children
        return pages[path]

    return visit(schematic)


def assets(source, board):
    """Collect referenced sheets and project-local KiCad libraries, never the whole project."""
    root = source.parent.resolve()
    files = {}
    external = set()

    def add(path):
        if not path.is_file() or not path.resolve().is_relative_to(root):
            raise ValueError(f"invalid project file: {path.name}")
        key = path.relative_to(root)
        if ".." in key.parts or any(node.is_symlink() for node in [path, *path.parents] if node != root):
            raise ValueError(f"ambiguous project path: {key}")
        files[key] = path

    def reference(uri, kind, suffixes):
        if isinstance(uri, str) and re.match(r"^\$\{KICAD\d+_" + kind + r"_DIR\}/", uri):
            rel = uri.split("/", 1)[1].replace("\\", "/")
            if (".." in Path(rel).parts or Path(rel).is_absolute() or ":" in rel or "$" in rel
                    or Path(rel).suffix.lower() not in suffixes):
                raise ValueError(f"invalid external reference: {uri}")
            external.add(uri)
            return None
        return _local(root, uri, root, suffixes)

    _hierarchy(root / source.with_suffix(".kicad_sch").name, add)
    footprints = set()
    for part in board.root.all("footprint"):
        if len(part) < 2 or not isinstance(part[1], str):
            raise ValueError("invalid footprint identifier")
        footprints.add(part[1])
    for table, ext, kind in (("sym-lib-table", ".kicad_sym", "SYMBOL"), ("fp-lib-table", ".pretty", "FOOTPRINT")):
        path = root / table
        if not path.exists() and not path.is_symlink():
            continue
        add(path)
        names = set()
        for lib in _read(path, table.replace("-", "_")).all("lib"):
            if any(len(lib.all(key)) != 1 or len(lib.get(key)) != 2 for key in ("name", "type", "uri")):
                raise ValueError(f"missing or ambiguous library entry in {table}")
            nickname = lib.val("name")
            if not isinstance(nickname, str) or not nickname or nickname in names or lib.val("type") != "KiCad":
                raise ValueError(f"invalid or unsupported library entry in {table}")
            names.add(nickname)
            uri = lib.val("uri", "")
            target = reference(uri, kind, {ext})
            if target is None:
                continue
            if ext == ".pretty":
                if target.is_symlink() or not target.is_dir():
                    raise ValueError(f"invalid footprint library: {uri}")
                prefix = nickname + ":"
                for name in sorted(footprints):
                    if name.startswith(prefix):
                        stem = name[len(prefix):]
                        if not stem or "/" in stem or chr(92) in stem:
                            raise ValueError(f"invalid footprint name: {name}")
                        part = _local(root, stem + ".kicad_mod", target, {".kicad_mod"})
                        _read(part, "footprint")
                        add(part)
            else:
                _read(target, "kicad_symbol_lib")
                add(target)
    for part in board.root.all("footprint"):
        for model in part.all("model"):
            if len(model) < 2:
                raise ValueError("missing 3D model path")
            target = reference(model[1], "3DMODEL", {".wrl", ".step", ".stp"})
            if target is not None:
                add(target)
    return files, sorted(external)


def _verify_sheets(schematic, sheets):
    uid, children = _hierarchy(schematic, lambda path: None)
    actual = set()
    for page in sheets:
        key = page.get("uuid_path") if isinstance(page, dict) else None
        if not isinstance(key, str) or key in actual or not isinstance(page.get("violations"), list):
            raise ValueError("malformed or duplicate ERC sheet")
        actual.add(key)
    pending = [("/" + uid, children)]
    while pending:
        key, children = pending.pop()
        if key not in actual:
            raise ValueError(f"missing ERC sheet: {key}")
        actual.remove(key)
        pending.extend((key + "/" + child, nested) for child, nested in children.items())
    if actual:
        raise ValueError("unexpected ERC sheet")


def erc(tool, board):
    report = board.parent / "erc.json"
    schematic = board.with_suffix(".kicad_sch")
    if report.exists() or report.is_symlink():
        raise ValueError("pre-existing ERC report in work directory")
    result = drc.run(tool.cmd + ["sch", "erc", "--format", "json", "--severity-all",
                                 "-o", report, schematic])
    if result.returncode or not report.is_file():
        raise ValueError(f"KiCad ERC failed: {result.stderr}")
    doc = plan.read_json(report)
    sheets = doc.get("sheets") if isinstance(doc, dict) else None
    if not isinstance(sheets, list) or not sheets:
        raise ValueError("missing ERC sheets")
    levels = doc.get("included_severities")
    if (doc.get("source") != schematic.name or not isinstance(levels, list) or len(levels) != 3
            or not all(level in levels for level in ("error", "warning", "exclusion"))):
        raise ValueError("ERC report does not cover this schematic and all severities")
    ignored = doc.get("ignored_checks", [])
    if not isinstance(ignored, list) or any(not isinstance(r, dict) or not isinstance(r.get("key"), str) for r in ignored):
        raise ValueError("malformed ignored ERC checks")
    skipped = {r["key"] for r in ignored} & {"pin_not_connected", "label_dangling", "pin_to_pin", "pin_not_driven",
                                            "power_pin_not_driven", "hier_label_mismatch", "wire_dangling"}
    if skipped:
        raise ValueError(f"critical ERC checks disabled: {sorted(skipped)}")
    _verify_sheets(schematic, sheets)
    counts = {"sheets": len(sheets), "errors": 0, "warnings": 0, "exclusions": 0}
    for page in sheets:
        for item in page["violations"]:
            if (not isinstance(item, dict) or item.get("severity") not in ("error", "warning", "exclusion")
                    or not isinstance(item.get("excluded", False), bool)):
                raise ValueError("malformed ERC report item")
            severity = "exclusion" if item.get("excluded") else item["severity"]
            counts[severity + "s"] += 1
    return counts
