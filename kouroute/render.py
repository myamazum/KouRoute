"""Pictures as SVG, with no extra library: every copper layer side by side, or a placement before and after."""
from xml.sax.saxutils import escape

COLOURS = ["#c8433a", "#c77d1e", "#3a9a5b", "#8a4bb5", "#1d8f9e", "#8c6d31", "#5a6b7b", "#3563c4"]


def path(pts):
    return "M" + "L".join("%.3f %.3f" % p for p in pts) + "Z"


def render(b, svg, title=""):
    edge = b.outlines + b.holes
    xs, ys = [p[0] for o in edge for p in o], [p[1] for o in edge for p in o]
    x0, y0, w, h = min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)
    gap, head = w * 0.06, max(w, h) * 0.085
    layers = b.copper
    cols = min(len(layers), 2 if len(layers) <= 4 else 3)
    rows = -(-len(layers) // cols)
    top = head if title else 0
    tw, th = cols * w + (cols + 1) * gap, rows * (h + head) + gap + top
    out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %.2f %.2f" width="%d" font-family="sans-serif">' % (tw, th, 640 * cols),
           '<rect width="100%" height="100%" fill="#fff"/>']
    if title:
        out.append('<text x="%.2f" y="%.2f" font-size="%.2f" font-weight="bold" fill="#111">%s</text>' % (gap, head * 0.7, head * 0.5, escape(title)))
    outline = "".join(path(o) for o in edge)
    vias = [t for t in b.tracks if t.via]
    for k, layer in enumerate(layers):
        c = COLOURS[0] if k == 0 else COLOURS[-1] if k == len(layers) - 1 else COLOURS[1 + (k - 1) % (len(COLOURS) - 2)]
        ox, oy = gap + (k % cols) * (w + gap), top + head + (k // cols) * (h + head)
        out.append('<text x="%.2f" y="%.2f" font-size="%.2f" fill="%s">%s</text>' % (ox, oy - head * 0.25, head * 0.42, c, escape(b.title[layer])))
        out.append('<g transform="translate(%.3f %.3f)"><path d="%s" fill="#f5f6f4" stroke="#222" stroke-width="%.3f" fill-rule="evenodd"/>'
                   % (ox - x0, oy - y0, outline, w * 0.003))
        d = [path(o) for z in b.zones if not z.rule for o in z.fills.get(layer, []) if len(o) > 2]
        if d:
            out.append('<path d="%s" fill="%s" fill-opacity=".22" fill-rule="evenodd"/>' % ("".join(d), c))
        width = {}
        for t in b.tracks:
            if t.layer == layer:
                width.setdefault(t.size, []).append("M" + "L".join("%.3f %.3f" % p for p in t.pts))
        for size, seg in sorted(width.items()):
            out.append('<path d="%s" fill="none" stroke="%s" stroke-width="%.3f" stroke-linecap="round"/>' % ("".join(seg), c, size))
        out.append('<path d="%s" fill="%s"/>' % ("".join(path(o) for p in b.pads for o in p.polys.get(layer, [])), c))
        for v in vias:
            out.append('<circle cx="%.3f" cy="%.3f" r="%.3f" fill="#333"/>' % (*v.pts[0], v.size / 2))
        for p in b.pads:
            if p.drill:
                out.append('<circle cx="%.3f" cy="%.3f" r="%.3f" fill="#fff" stroke="#222" stroke-width="%.3f"/>' % (p.x, p.y, p.drill / 2, w * 0.001))
        out.append("</g>")
    out.append("</svg>")
    with open(svg, "w", encoding="utf-8") as f:
        f.write("\n".join(out))


def render_placement(b, before, after, moved, svg, strips=((), ())):
    """Front and back, now and new; the parts with True in moved are blue, wide copper is orange.  Without before, new alone.  The back is seen through the board, as in KiCad."""
    edge = b.outlines + b.holes
    xs, ys = [p[0] for o in edge for p in o], [p[1] for o in edge for p in o]
    x0, y0, w, h = min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)
    gap, head = w * 0.06, max(w, h) * 0.085
    out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %.2f %.2f" width="1280" font-family="sans-serif">' % ((2 * w + 3 * gap) if before else (w + 2 * gap), 2 * (h + head) + gap),
           '<rect width="100%" height="100%" fill="#fff"/>']
    blue = moved

    def path(pts):                                  # two decimals are enough here and keep the file small
        return "M" + "L".join("%.2f %.2f" % p for p in pts) + "Z"
    for side, layer in enumerate((b.copper[0], b.copper[-1])):
        for k, (word, parts) in enumerate((("now", before), ("new", after))):
            if parts is None:
                continue
            ox, oy = gap + k * (w + gap) * (before is not None), head + side * (h + head)
            out.append('<text x="%.2f" y="%.2f" font-size="%.2f" fill="#222">%s, %s</text>' % (ox, oy - head * 0.25, head * 0.42, escape(b.title[layer]), word))
            out.append('<g transform="translate(%.3f %.3f)"><path d="%s" fill="#f5f6f4" stroke="#222" stroke-width="%.3f" fill-rule="evenodd"/>'
                       % (ox - x0, oy - y0, "".join(path(o) for o in edge), w * 0.003))
            for p, m in zip(parts, blue):
                if p.side == side:
                    out.append('<path d="%s" fill="%s" stroke="%s" stroke-width="%.3f"/>' % ("".join(map(path, p.court)), "#cfe3fb" if m else "#e4e4e0",
                                                                                          "#2f6fbf" if m else "#999", w * 0.0015))
            for z in strips[k]:                     # over the parts and under the pads
                if layer in z.layers:
                    out.append('<path d="%s" fill="#f2a33a" fill-opacity="0.75"/>' % "".join(path(o) for o in z.outline))
            for p, m in zip(parts, blue):
                pads = "".join(path(o) for q in p.pads for o in q.polys.get(layer, []))
                if pads:
                    out.append('<path d="%s" fill="%s"/>' % (pads, "#2f6fbf" if m else "#a08a5a"))
            for p in parts:                         # the reference, as large as it fits, along the longer side
                if p.side == side and p.ref and p.pads:
                    wide, high = p.box if round(p.a / 90) % 2 == 0 else p.box[::-1]
                    size = min(max(wide, high) / (0.62 * len(p.ref) + 0.2), min(wide, high) * 0.85, w * 0.04)
                    out.append('<text transform="translate(%.2f %.2f)%s" font-size="%.2f" text-anchor="middle" dy="0.35em" fill="#111" stroke="#fff" stroke-width="%.3f" paint-order="stroke">%s</text>'
                               % (*p.mid, " rotate(-90)" * (high > wide), size, size * 0.18, escape(p.ref)))
            out.append("</g>")
    out.append("</svg>")
    with open(svg, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
