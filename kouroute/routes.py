"""Turn the routes written by pfr into tracks and vias."""
from .board import Track


def read_routes(board, path, info):
    """Add the routes in the file to the board.  info comes from export_grid.export."""
    g, seen, new, thin = info["g"], set(), [], set()

    def xy(cell):
        return round(info["x0"] + (cell[1] + 0.5) * g, 6), round(info["y0"] + (cell[0] + 0.5) * g, 6)

    def via(net, cell):
        if (net["name"], cell) not in seen:
            seen.add((net["name"], cell))
            new.append(Track(net["name"], [xy(cell)], net["via"], None, net["drill"]))

    def line(net, layer, cells, width):
        keep = cells[:1]                            # drop the cells in the middle of straight runs
        for a, c in zip(cells[1:], cells[2:]):
            p = keep[-1]
            d1, d2 = (a[0] - p[0], a[1] - p[1]), (c[0] - a[0], c[1] - a[1])
            if d1[0] * d2[1] != d1[1] * d2[0] or d1[0] * d2[0] + d1[1] * d2[1] < 0:
                keep.append(a)
        keep.append(cells[-1])
        for a, c in zip(keep, keep[1:]):
            key = (net["name"], layer) + tuple(sorted((a, c)))
            if a != c and key not in seen:
                seen.add(key)
                new.append(Track(net["name"], [xy(a), xy(c)], width, info["layers"][layer]))
                if width < net["w"]:
                    thin.add(new[-1].uid)

    net = None
    with open(path) as f:
        for ln in f:
            tk = ln.split()
            if not tk:
                continue
            if tk[0] == "NET":
                net = info["nets"][tk[1]]
            elif tk[0] == "V":
                via(net, (int(tk[1]), int(tk[2])))
            elif tk[0] in "PN":
                v = [int(x) for x in tk[1:]]
                run, width = [], net["neck" if tk[0] == "N" else "w"]
                for l, j, i in zip(v[::3], v[1::3], v[2::3]):
                    if run and run[0] != l:
                        line(net, run[0], run[1:], width)
                        via(net, (j, i))
                        run = []
                    run = run or [l]
                    run.append((j, i))
                line(net, run[0], run[1:], width)
    board.tracks = board.tracks + new
    print("    added tracks %d, vias %d" % (sum(not t.via for t in new), sum(t.via for t in new)))
    if thin:
        print("    necks of %g mm at narrow pins: %s" % (info["neck"], ", ".join(sorted({t.net for t in new if t.uid in thin}))))
    return thin
