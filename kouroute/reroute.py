"""Limit a routing run to named signal nets and check the retained copper."""
from collections import Counter

from .config import matches


class RerouteError(ValueError):
    pass


def grouped(board):
    members = set()
    for key in ("group", "generated"):
        for node in board.root.all(key):
            for entry in node.all("members"):
                if any(not isinstance(x, str) for x in entry[1:]):
                    raise RerouteError("unsupported group member representation")
                members.update(entry[1:])
    return members


def indexed(board):
    result = {}
    for t in board.tracks:
        if not board._uid(t.node) or t.uid in result:
            raise RerouteError("existing copper needs unique, stable UUIDs")
        result[t.uid] = t
    return result


def _geometry(t):
    """Compare the actual arc midpoint, not the sampled polyline."""
    n = t.node
    points = (t.pts[0], t.pts[-1])
    via_type = tuple(k for k in ("micro", "blind", "buried") if n.flag(k))
    return (t.net, n[0], min(points, points[::-1]), n.nums("mid"), t.size, t.drill,
            t.layer, tuple((n.get("layers") or [])[1:]), via_type, n.flag("locked"))


def retained(board, nets):
    return {uid: _geometry(t) for uid, t in indexed(board).items()
            if t.net not in nets or t.node.flag("locked")}


def protect_pairs(board, nets, cfg):
    """Selected-net mode does not route pairs or tune lengths together."""
    if cfg.get("pairs") or cfg.get("match"):
        raise RerouteError("selected-net routing does not support pairs or match settings")
    # Until the upstream differential-pair implementation is merged, use its
    # naming convention conservatively. Both members must remain untouched.
    names = set(board.nets()) | {t.net for t in board.tracks if t.net}
    changes = {"+": "-", "-": "+", "P": "NM", "N": "P", "M": "P",
               "p": "nm", "n": "p", "m": "p"}
    for name in sorted(nets):
        k = len(name.rstrip("0123456789_")) - 1
        if k <= 0:
            continue
        for letter in changes.get(name[k], ""):
            other = name[:k] + letter + name[k + 1:]
            if other in names:
                raise RerouteError("possible differential pair %s / %s: reroute as a pair instead"
                                   % (name, other))


def prepare(board, nets, cfg):
    """Validate the entire selection before removing any tracks."""
    protect_pairs(board, nets, cfg)
    groups = grouped(board)
    pads = Counter(p.net for p in board.pads if p.net and p.polys and not p.npth)
    reserved = {z.net for z in board.zones if not z.rule} | set(cfg["planes"])
    reserved.update(p["net"] for p in cfg["pours"])
    reserved.update(n for _, n, shapes in board.drawings if shapes)
    for name in sorted(nets):
        if not name or name not in board.nets():
            raise RerouteError("unknown net (use the exact full name): %r" % name)
        if name in reserved or matches(name, cfg["skip_nets"]):
            raise RerouteError("cannot reroute a plane, zone, copper drawing or skipped net: " + name)
        if pads[name] < 2:
            raise RerouteError("fewer than two copper pads on " + name)
        tracks = [t for t in board.tracks if t.net == name]
        if any(t.uid in groups for t in tracks):
            raise RerouteError("group or length tuning pattern on " + name)
        if not any(not t.via and not t.node.flag("locked") for t in tracks):
            raise RerouteError("no unlocked trace on " + name)
    # Use existing planes but do not create new zones on a routed board.
    for net, layers in cfg["planes"].items():
        for layer in ([layers] if isinstance(layers, str) else layers):
            if not any(z.net == net and board.layer(layer) in z.layers and not z.rule for z in board.zones):
                raise RerouteError("missing existing plane for %s on %s" % (net, layer))
    before = retained(board, nets)
    board.tracks = [t for t in board.tracks if t.uid in before]
    return before


def verify(board, nets, before):
    """Outside the selection even adding a new track is a failure."""
    if retained(board, nets) != before:
        raise RerouteError("retained tracks, vias or locks changed during rerouting")
