"""The one settings file.  Everything has a default; a board can be routed with no settings file at all."""
import copy
import fnmatch
from pathlib import Path
import sys

from .jsonio import read_json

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
    if not isinstance(given, dict):
        raise ConfigError(f"{where} must be an object")
    bad = sorted(k for k in given if k not in allowed and not k.startswith("_"))
    if bad:
        raise ConfigError("unknown key in %s: %s" % (where, ", ".join(bad)))


def load(path=None):
    cfg = copy.deepcopy(DEFAULTS)
    if not path:
        return cfg
    try:
        user = read_json(Path(path))
    except ValueError as e:
        raise ConfigError("%s is not valid JSON: %s" % (path, e)) from e
    _check(user, DEFAULTS, path)
    _check(user.get("router", {}), DEFAULTS["router"], '"router"')
    _check(user.get("place", {}), DEFAULTS["place"], '"place"')
    for k, v in user.items():
        if k in ("router", "place"):
            cfg[k].update({a: b for a, b in v.items() if not a.startswith("_")})
        elif not k.startswith("_"):
            cfg[k] = v
    _validate(cfg)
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


def _number(value, name, *, positive=False, integer=False):
    valid = type(value) is int if integer else type(value) in (int, float)
    if not valid or not 0 <= value <= sys.float_info.max or (positive and value == 0):
        limit = "positive" if positive else "nonnegative"
        kind = "integer" if integer else "finite number"
        raise ConfigError(f"{name} must be a {limit} {kind}")


def _names(value, name, *, single=False, empty=False):
    if single and isinstance(value, str):
        value = [value]
    if (not isinstance(value, list) or (not value and not empty)
            or any(not isinstance(v, str) or not v.strip() for v in value)):
        raise ConfigError(f"expected nonempty names in {name}")


def _validate(cfg):
    """Reject malformed settings before preparing a board or allocating a grid."""
    _validate_place(cfg["place"])
    router = cfg["router"]
    for group, keys in [(cfg, ("via_in_pad", "vias_through_fixed_zones")),
                        (router, ("greedy", "reroute_all"))]:
        for key in keys:
            if type(group[key]) is not bool:
                raise ConfigError(f"{key} must be true or false")
    _number(cfg["cycles"], "cycles", integer=True, positive=True)
    _number(cfg["grid_mm"], "grid_mm", positive=True)
    for key in ("margin_mm", "ripup_mm", "neck_mm"):
        _number(cfg[key], key)
    for key in ("edge_clearance_mm", "hole_clearance_mm", "hole_to_hole_mm", "npth_clearance_mm"):
        if cfg[key] is not None:
            _number(cfg[key], key)
    _number(router["patience"], "router.patience", integer=True)
    for key in ("iterations", "max_expand"):
        _number(router[key], "router." + key, integer=True, positive=True)
    for key in ("time_limit_s", "pf_start", "pf_mul", "pf_max", "history", "via_cost"):
        _number(router[key], "router." + key)
    if cfg["routing_layers"] is not None:
        _names(cfg["routing_layers"], "routing_layers")
    for key in ("skip_nets", "fixed_zones"):
        _names(cfg[key], key, single=True, empty=True)
    for key in ("planes", "layer_cost"):
        if not isinstance(cfg[key], dict):
            raise ConfigError(f"{key} must be an object")
        _names(list(cfg[key]), key, empty=True)
    if len(cfg["planes"]) > 8:
        raise ConfigError("at most 8 plane nets")
    for layers in cfg["planes"].values():
        _names(layers, "planes", single=True)
    for cost in cfg["layer_cost"].values():
        _number(cost, "layer_cost", positive=True)
        if cost < 1:
            raise ConfigError("layer_cost must be at least 1")
    for key, allowed in (("pairs", PAIR_KEYS), ("match", MATCH_KEYS)):
        if not isinstance(cfg[key], list):
            raise ConfigError(f"{key} must be an array")
        for entry in cfg[key]:
            _check(entry, allowed, key)
            _names(entry.get("nets"), key + ".nets", single=True)
            if "layers" in entry:
                _names(entry["layers"], key + ".layers")
            for field in sorted(allowed.intersection(entry) - {"nets", "layers"}):
                _number(entry[field], key + "." + field, positive=True)
    for key, allowed in (("net_rules", RULE_KEYS), ("pad_vias", PAD_VIA_KEYS), ("pours", POUR_KEYS)):
        if not isinstance(cfg[key], list):
            raise ConfigError(f"{key} must be an array")
        for entry in cfg[key]:
            _check(entry, allowed, key)
            if key == "pad_vias":
                _names(entry.get("nets", "*"), "pad_vias.nets", single=True)
            elif key == "net_rules":
                _names(entry.get("nets"), "net_rules.nets", single=True)
            else:
                _names([entry.get("net")], "pours.net")
                _names(entry.get("layers"), "pours.layers")
                if entry.get("pads", "thermal") not in ("thermal", "solid", "none"):
                    raise ConfigError("pours.pads must be thermal, solid or none")
            for field in sorted(allowed.intersection(entry) - {"nets", "net", "layers", "pads"}):
                _number(entry[field], key + "." + field, integer=field == "priority",
                        positive=field not in ("clearance", "priority"))


def _validate_place(options):
    def coordinates(values, size):
        if (not isinstance(values, list) or len(values) != size or any(
                type(x) not in (float, int) or abs(x) > sys.float_info.max for x in values)):
            raise ConfigError(f"place requires a list of {size} finite coordinates")

    for key in ("parts", "large", "stay", "supplies"):
        _names(options[key], "place." + key, single=True, empty=True)
    for key in ("gap_mm", "ic_gap_mm", "good_gap_mm", "edge_mm", "escape_mm"):
        _number(options[key], "place." + key)
    if options["center"] is not None:
        coordinates(options["center"], 2)
    if options["marks"] not in ("corners", "stay"):
        raise ConfigError("place.marks must be corners or stay")
    if options["mirror"] not in ("", "x", "y", "xy"):
        raise ConfigError('place.mirror must be "", "x", "y" or "xy"')
    for key in ("near", "keepouts", "at", "apart", "short", "wide"):
        if not isinstance(options[key], list):
            raise ConfigError(f"place.{key} must be an array")
    for rule in options["near"]:
        _check(rule, NEAR_KEYS, "place.near")
        for key in ("part", "to", "nets"):
            _names(rule.get(key, "*" if key == "nets" else None), "place.near." + key, single=True)
        _number(rule.get("mm"), "place.near.mm", positive=True)
        if "weight" in rule:
            _number(rule["weight"], "place.near.weight", positive=True)
    seen = set()
    for rule in options["at"]:
        _check(rule, AT_KEYS, "place.at")
        ref = rule.get("part")
        _names([ref], "place.at.part")
        if ref in seen:
            raise ConfigError("duplicate place.at reference: " + ref)
        seen.add(ref)
        angle = rule.get("angle", 0)
        coordinates([rule.get("x"), rule.get("y"), angle], 3)
        if angle % 90:
            raise ConfigError("place.at.angle must be a multiple of 90")
    for rule in options["apart"]:
        _check(rule, APART_KEYS, "place.apart")
        for key in ("part", "from"):
            _names(rule.get(key), "place.apart." + key, single=True)
        _number(rule.get("mm"), "place.apart.mm", positive=True)
    for rule in options["short"]:
        _check(rule, SHORT_KEYS, "place.short")
        _names(rule.get("nets"), "place.short.nets", single=True)
        _number(rule.get("weight"), "place.short.weight", positive=True)
    for rule in options["wide"]:
        _check(rule, WIDE_KEYS, "place.wide")
        for key in ("nets", "parts"):
            _names(rule.get(key), "place.wide." + key, single=True)
        _number(rule.get("width"), "place.wide.width", positive=True)
        if "clearance" in rule:
            _number(rule["clearance"], "place.wide.clearance")
        if rule.get("side", "F") not in ("F", "B", "both"):
            raise ConfigError("place.wide.side must be F, B or both")
    for entry in options["keepouts"]:
        _check(entry, KEEPOUT_KEYS, "place.keepouts")
        if entry.get("side") not in ("F", "B"):
            raise ConfigError("place.keepouts.side must be F or B")
        coordinates(entry.get("box"), 4)
