"""The one settings file.  Everything has a default; a board can be routed with no settings file at all."""
import copy
import fnmatch
import json

DEFAULTS = {
    "grid_mm": 0.05,             # cell size
    "margin_mm": 0.02,           # added to every spacing to absorb grid rounding
    "routing_layers": None,      # e.g. ["F.Cu", "In2.Cu", "B.Cu"]; None = every copper layer that is not a plane
    "planes": {},                # {"GND": "In1.Cu"}: these nets are joined by dropping a via onto that layer
    "layer_cost": {},            # cost of one step per layer; default 1.15 on the outer layers, 1.0 inside
    "net_rules": [],             # first match wins; anything not given comes from the board's net class
    "skip_nets": [],             # patterns of nets to leave alone
    "pairs": [],                 # differential pairs, routed side by side before all others: [{"nets": "USB_D*", "width": 0.2, "gap": 0.15}]
    "match": [],                 # nets or pairs of equal length: [{"nets": "CSI_*", "within": 0.5}]
    "fixed_zones": [],           # patterns: zones of these nets on routing layers are kept as solid obstacles/copper
    "edge_clearance_mm": None,   # None = the value in the board's design rules
    "hole_clearance_mm": None,
    "hole_to_hole_mm": None,
    "npth_clearance_mm": None,   # copper to unplated holes; None = the larger of clearance and hole clearance
    "neck_mm": 1.0,              # a pin too narrow for its track: this far from the pad, use the smallest width of the board; 0 = never
    "via_in_pad": False,         # True needs filled and capped vias at the board house
    "pad_vias": [],              # vias inside large pads of plane nets: [{"nets": "GND", "min_size": 2.0, "pitch": 1.2}]
    "vias_through_fixed_zones": True,
    "router": {
        "iterations": 150, "time_limit_s": 1800, "patience": 60,
        "pf_start": 0.5, "pf_mul": 1.5, "pf_max": 2000, "history": 1.0, "via_cost": 10,
        "max_expand": 6000000, "greedy": False, "reroute_all": False,
    },
    "cycles": 8,                 # route -> import -> DRC -> remove violations -> route what is left
    "ripup_mm": 1.0,             # from the 3rd cycle: rip nets this close to an open pad (grows when stuck)
    "place": {                   # used by "kouroute place" only
        "parts": ["*[RCL]_0402*", "*[RCL]_0201*"],      # footprint names or references; only parts with two pads
        "large": [],             # larger parts to place too, such as ["U*", "Q*", "L*"]; best leave connectors and holes to people
        "at": [],                # [{"part": "J1", "x": 10, "y": 3, "angle": 90}]: put this part there first, with its middle on x, y
        "stay": [],              # references that stay where they are all the same
        "marks": "corners",      # alignment marks (fiducials): "corners" puts them near the corners first; "stay" leaves them, on the board or beside it
        "gap_mm": 0.2,           # smallest distance between two courtyards
        "ic_gap_mm": 0.6,        # the same next to ICs and connectors (5 pads or more), so that a via fits between
        "good_gap_mm": 0.5,      # the distance to aim for
        "edge_mm": 0.3,          # courtyard to board edge
        "escape_mm": 1.3,        # room to leave in front of their pins
        "mirror": "",            # "x" (left and right halves), "y" (top and bottom) or "xy": mirrored parts stay mirrored
        "center": None,          # [x, y] of the mirror axes; None = the middle of the mounting holes, or of the board
        "supplies": [],          # supply nets; found by themselves: "+...", planes, nets with two capacitors to ground
        "near": [{"part": "C*", "to": "[XY]*", "mm": 3.0}, {"part": "[XY]*", "to": "U*", "mm": 6.0},
                 {"part": "R*", "to": "U*", "nets": "*FB*", "mm": 3.5}],
        "apart": [],             # [{"part": "L*", "from": "Y*", "mm": 5}]: parts that must not stand close to each other
        "wide": [],                  # strips of wide copper: [{"nets": "MOTOR_*", "parts": ["Q*", "J*"], "width": 2.0, "side": "F"}]
        "short": [],             # [{"nets": "PH_*", "weight": 3}]: nets whose length counts more, such as those with high current
        "keepouts": [],          # [{"side": "F", "box": [x1, y1, x2, y2]}]; mirrored too
    },
    "pours": [],                 # after routing: [{"net": "GND", "layers": ["F.Cu", "B.Cu"]}]
}
AT_KEYS, WIDE_KEYS = {"part", "x", "y", "angle"}, {"nets", "parts", "width", "side", "clearance"}
NEAR_KEYS, APART_KEYS, SHORT_KEYS, KEEPOUT_KEYS = {"part", "to", "mm", "nets", "weight"}, {"part", "from", "mm"}, {"nets", "weight"}, {"side", "box"}
RULE_KEYS = {"nets", "width", "retry_width", "clearance", "via", "drill"}
PAIR_KEYS, MATCH_KEYS = {"nets", "width", "gap", "via_gap", "skew", "layers"}, {"nets", "within"}
PAD_VIA_KEYS = {"nets", "min_size", "pitch", "via", "drill"}
POUR_KEYS = {"net", "layers", "clearance", "min_width", "priority", "pads"}


class ConfigError(Exception):
    pass


def _check(given, allowed, where):
    bad = sorted(k for k in given if k not in allowed and not k.startswith("_"))
    if bad:
        raise ConfigError("unknown key in %s: %s" % (where, ", ".join(bad)))


def load(path=None):
    cfg = copy.deepcopy(DEFAULTS)
    if not path:
        return cfg
    with open(path, encoding="utf-8") as f:
        try:
            user = json.load(f)
        except ValueError as e:
            raise ConfigError("%s is not valid JSON: %s" % (path, e))
    _check(user, DEFAULTS, path)
    _check(user.get("router", {}), DEFAULTS["router"], '"router"')
    for r in user.get("net_rules", []):
        _check(r, RULE_KEYS, '"net_rules"')
        if "nets" not in r:
            raise ConfigError('every entry of "net_rules" needs "nets"')
    for p in user.get("pad_vias", []):
        _check(p, PAD_VIA_KEYS, '"pad_vias"')
        if p.get("pitch", 1) <= 0:
            raise ConfigError('"pitch" in "pad_vias" must be more than 0')
    for name, keys in (("pairs", PAIR_KEYS), ("match", MATCH_KEYS)):
        for p in user.get(name, []):
            _check(p, keys, '"%s"' % name)
            if "nets" not in p:
                raise ConfigError('every entry of "%s" needs "nets"' % name)
            if any(not isinstance(p[k], (int, float)) or p[k] <= 0 for k in keys - {"nets", "layers"} if k in p):
                raise ConfigError('"%s": widths, gaps and lengths are numbers above 0' % name)
    for p in user.get("pours", []):
        _check(p, POUR_KEYS, '"pours"')
    place = user.get("place", {})
    _check(place, DEFAULTS["place"], '"place"')
    for n in place.get("near", []):
        _check(n, NEAR_KEYS, '"near"')
        if not {"part", "to", "mm"} <= set(n):
            raise ConfigError('every entry of "near" needs "part", "to" and "mm"')
    for n in place.get("at", []):
        _check(n, AT_KEYS, '"at"')
        if not {"part", "x", "y"} <= set(n) or n.get("angle", 0) % 90:
            raise ConfigError('every entry of "at" needs "part" (one reference), "x" and "y"; "angle" is a multiple of 90')
    for name, keys in (("apart", APART_KEYS), ("short", SHORT_KEYS)):
        for n in place.get(name, []):
            _check(n, keys, '"%s"' % name)
            if set(n) < keys:
                raise ConfigError('every entry of "%s" needs %s' % (name, ", ".join('"%s"' % k for k in sorted(keys))))
    for n in place.get("wide", []):
        _check(n, WIDE_KEYS, '"wide"')
        if not {"nets", "parts", "width"} <= set(n) or n.get("side", "F") not in ("F", "B", "both"):
            raise ConfigError('every entry of "wide" needs "nets", "parts" and "width"; "side" is "F", "B" or "both"')
    for k in place.get("keepouts", []):
        _check(k, KEEPOUT_KEYS, '"keepouts"')
        if k.get("side") not in ("F", "B") or len(k.get("box", [])) != 4:
            raise ConfigError('every entry of "keepouts" needs "side" ("F" or "B") and "box" ([x1, y1, x2, y2])')
    if place.get("mirror", "") not in ("", "x", "y", "xy"):
        raise ConfigError('"mirror" is "", "x", "y" or "xy"')
    if place.get("marks", "corners") not in ("corners", "stay"):
        raise ConfigError('"marks" is "corners" or "stay"')
    for k, v in user.items():
        if k in ("router", "place"):
            cfg[k].update({a: b for a, b in v.items() if not a.startswith("_")})
        elif not k.startswith("_"):
            cfg[k] = v
    if len(cfg["planes"]) > 8:
        raise ConfigError("at most 8 plane nets")
    return cfg


def matches(name, patterns):
    """Shell-style patterns (* and ?), tried on the full name and on the part after the last '/'."""
    if isinstance(patterns, str):
        patterns = [patterns]
    short = name.rsplit("/", 1)[-1]
    return any(name == p or fnmatch.fnmatchcase(name, p) or fnmatch.fnmatchcase(short, p) for p in patterns)


def rule_for(cfg, name):
    for r in cfg["net_rules"]:
        if matches(name, r["nets"]):
            return r
    return {}
