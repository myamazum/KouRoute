# Copyright (c) 2026 Mitsuhiro Yamazumi
# SPDX-License-Identifier: MIT
"""Shared strict JSON reader for routing plans and settings."""
import json
import math


def unique(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError("duplicate setting: " + key)
        data[key] = value
    return data


def read_json(path):
    """Reject duplicate keys and non-finite values, including overflow such as 1e999."""
    def real(text):
        value = float(text)
        if not math.isfinite(value):
            raise ValueError(f"non-finite number {text} in {path.name}")
        return value

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique,
                      parse_float=real, parse_constant=real)
