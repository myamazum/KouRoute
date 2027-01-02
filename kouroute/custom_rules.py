# Copyright (c) 2026 Mitsuhiro Yamazumi
# SPDX-License-Identifier: MIT
"""Structural checks for KiCad version 1 custom design rule files."""
import re
from pathlib import Path

from .board import BoardError
from .sexpr import Node, parse


def validate(board):
    """Return whether a file was structurally checked, not whether its rules are valid."""
    path = Path(board).with_suffix(".kicad_dru")
    if not path.exists():
        return False
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeError as exc:
        raise BoardError(f"cannot read {path.name}: expected UTF-8 text") from exc
    # Comments outside quoted strings are not part of the expression.
    # A token scanner must consume every character; parse() alone ignores gaps.
    scanner = re.compile(r'#[^\n]*|\s+|[()]|"(?:[^"\\]|\\.)*"|[^\s()"#]+', re.S)
    pos, depth, chunks = 0, 0, []
    for match in scanner.finditer(text):
        if match.start() != pos:
            raise BoardError(f"invalid token in {path.name} at character {pos}")
        pos = match.end()
        token = match.group()
        if token.startswith("#"):
            continue
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
            if depth < 0:
                raise BoardError(f"unexpected closing parenthesis in {path.name}")
        chunks.append(token)
    if pos != len(text) or depth:
        raise BoardError(f"unclosed string or form in {path.name}")
    try:
        forms = parse("(rules\n" + "".join(chunks) + "\n)")[1:]
    except (IndexError, ValueError) as exc:
        raise BoardError(f"cannot parse {path.name}: {exc}") from exc
    if not forms or forms[0] != ["version", "1"]:
        raise BoardError(f"expected (version 1) in {path.name}")
    for rule in forms[1:]:
        if (not isinstance(rule, Node) or len(rule) < 3 or rule[0] != "rule"
                or not isinstance(rule[1], str) or not rule[1].strip() or not rule.all("constraint")
                or any(not isinstance(field, Node) or len(field) < 2
                       or field[0] not in ("condition", "constraint", "layer", "severity")
                       or not isinstance(field[1], str) or not field[1]
                       or (field[0] != "constraint" and len(field) != 2)
                       for field in rule[2:])):
            raise BoardError(f"malformed or unsupported rule in {path.name}")
    return True
