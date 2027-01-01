"""KouESC independent design audit. No router imports. No acceptance for production."""

from .model import PH, pins, build
from .mesh import rho, barrel
import json, math, itertools, numpy as np
from .heat import Heat
from .limits import envelope
import csv, collections
from pathlib import Path


def write(path, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)


def scenarios():
    choices = list(itertools.permutations("UVW", 2))
    single = [[(str(m) + a, str(m) + b)] for m in range(1, 5) for a, b in choices]
    all4 = [
        [(str(m) + a, str(m) + b) for m, (a, b) in enumerate(u, 1)]
        for u in itertools.product(choices, repeat=4)
    ]
    return single + all4


def counts(current, d, length, c):
    r = rho(c) * length / barrel(d, c)
    vmax = c["via_drop_mV"]
    pmax = c["barrel_loss_mW"]
    K = c["share_factor"]
    nV = math.ceil(current * r / vmax)
    nP = math.ceil(current * math.sqrt(r / pmax))
    nK = math.ceil(K * current * max(r / vmax, math.sqrt(r / pmax)))
    return dict(
        A=current,
        length_mm=length,
        barrel_mohm=r,
        n_drop=nV,
        n_loss=nP,
        n_ideal=max(nV, nP),
        n_imbalance=nK,
    )


def trunks(board):
    g = collections.defaultdict(list)
    for n, l, w, s, t in board["trunks"]:
        if l != 0 or w != 2:
            raise ValueError("trunk")
        g[n].append((s, t))
    result = {}
    for p in PH:
        n = "/Cell_M" + p[0] + "/PH_" + p[1]
        _, lo, _, tp = pins(p)
        pads = board["nets"][n]["pads"]
        start = pads[lo + ".9"][2]
        end = pads[tp + ".1"][2]
        edges = g[n].copy()
        L = 0
        while edges:
            near = [e for e in edges if start in e]
            if len(near) != 1:
                raise ValueError("trunk continuity")
            a, b = near[0]
            edges.remove(near[0])
            L += math.dist(a, b)
            start = b if start == a else a
        if start != end:
            raise ValueError("trunk endpoint")
        result[p] = L
    return result


def analyze(opt, boards):
    c = json.loads(Path(opt.config).read_text())
    if any(
        not math.isfinite(v)
        for val in c.values()
        for v in (val if isinstance(val, list) else [val])
    ):
        raise ValueError("nonfinite design assumption")
    if not c["h_W_m2K"] or not all(
        math.isfinite(x) and x > 0 for x in (opt.plane, opt.fine)
    ):
        raise ValueError("empty cooling list or invalid pitch")
    if not (
        len(c["foil_um"]) == 6
        and len(c["gap_fraction"]) == 5
        and abs(sum(c["gap_fraction"]) - 1) < 1e-8
        and min(
            c["foil_um"]
            + c["gap_fraction"]
            + c["h_W_m2K"]
            + [
                c[k]
                for k in (
                    "test_A",
                    "via_drop_mV",
                    "barrel_loss_mW",
                    "plating_um",
                    "battery_shunt_mohm",
                    "sheet_W_K",
                    "rise_K",
                    "loop_drop_mV",
                )
            ]
            + [rho(c)]
        )
        > 0
        and c["share_factor"] >= 1
    ):
        raise ValueError("invalid design assumptions")
    out = Path(opt.out)
    out.mkdir(exist_ok=True, parents=True)
    save = lambda name, rows: write(out / (name + ".csv"), rows)
    base = next(iter(boards.values()))
    I = c["test_A"]
    t = base["thickness_mm"]
    pads = []
    lens = {}
    for name, b in boards.items():
        lens[name] = trunks(b)
        if any(b[k] != base[k] for k in ["outline", "thickness_mm"]) or any(
            g != base["nets"][n] for n, g in b["nets"].items() if "/PH_" not in n
        ):
            raise ValueError("run independent boards separately")
        for p in sorted(b["large"], key=lambda r: r["pin"]):
            pads.append(
                dict(
                    board=name,
                    pin=p["pin"],
                    net=p["net"],
                    x=p["xy"][0],
                    y=p["xy"][1],
                    count=len(p["centers"]),
                    centers=p["centers"],
                )
            )
    save("pads", pads)
    S = scenarios()
    H = np.array([[int(any(x == p for x, y in s)) for p in PH] for s in S])
    L = np.array([[int(any(y == p for x, y in s)) for p in PH] for s in S])
    labels = [" ".join(x + ">" + y[-1] for x, y in s) for s in S]
    nets = {}
    check = []
    phase = []
    vias = []
    states = []
    hot = []
    therm = []
    bounds = []

    def get(b, k, name):
        z = build(b, k, opt.plane if k in ("BAT", "GND") else opt.fine, c, opt.uniform)
        check.append(
            dict(
                board=name,
                key=k,
                grid=z.h,
                edges=len(z.cur),
                detached_nodes=z.detached,
                kcl_A=z.kcl,
                reciprocity_mohm=abs(z.Z - z.Z.T).max(),
            )
        )
        return z

    for k in ("BAT", "GND"):
        nets[k] = get(base, k, "common")
        print(k, nets[k].cuZ.diagonal(), flush=True)
    for p in PH:
        nets["SH" + p] = get(base, "SH" + p, "common")

    def charges(k):
        if k == "BAT":
            return H
        if k == "GND":
            return L
        j = PH.index(k[-2:])
        return (
            L[:, j : j + 1]
            if k.startswith("SH")
            else np.column_stack([H[:, j], L[:, j]])
        )

    for name, b in boards.items():
        for p in PH:
            z = nets[p] = get(b, p, name)
            j = PH.index(p)
            sh = nets["SH" + p]
            v = sh.vcur[:, 0, 0]
            phase.append(
                dict(
                    board=name,
                    phase=p,
                    length_mm=lens[name][p],
                    line_mohm=lens[name][p] * rho(c) / (2 * c["foil_um"][0] * 0.001),
                    HT_mohm=z.Z[0, 0],
                    TL_mohm=z.Z[1, 1],
                    HL_mohm=z.Z.sum(),
                    SH_mohm=sh.Z[0, 0],
                    SH_vias=len(v),
                    SH_peak_A=I * abs(v).max(),
                    SH_effective=1 / (v @ v),
                    BAT_cu_mohm=nets["BAT"].cuZ[j, j],
                    GND_mohm=nets["GND"].Z[j, j],
                )
            )
        loss = {}
        peak = np.zeros(len(S))
        for k, z in nets.items():
            U = charges(k) * I
            loss[k] = ((U @ z.cuZ) * U).sum(axis=1)
            if len(z.vias):
                bounds.extend(envelope(z, U, labels, c, name))
                peak = np.maximum(
                    peak, np.max(abs(U @ z.vcur.reshape(-1, len(z.Z)).T), axis=1)
                )
        W = sum(loss.values())
        B = nets["BAT"]
        br = I * H @ B.extra.T
        for j, s in enumerate(S):
            drop = W[j] / (len(s) * I)
            states.append(
                dict(
                    board=name,
                    state=labels[j],
                    motors=len(s),
                    cu_W=W[j] / 1000,
                    mean_cu_mV=drop,
                    exceeds_mean_drop=drop > c["loop_drop_mV"],
                    via_peak_A=peak[j],
                    input_cu_W=loss["BAT"][j] / 1000,
                    return_W=loss["GND"][j] / 1000,
                    other_cu_W=(W[j] - loss["BAT"][j] - loss["GND"][j]) / 1000,
                    **{f"R{10+i}_A": v for i, v in enumerate(br[j])},
                )
            )
        print(
            name,
            "W",
            W[:24].min() / 1000,
            W[:24].max() / 1000,
            W[24:].min() / 1000,
            W[24:].max() / 1000,
            flush=True,
        )
        for tag, j in [
            ("one", int(W[:24].argmax())),
            ("four", 24 + int(W[24:].argmax())),
            ("fixed", labels.index("1U>W 2U>W 3U>W 4U>W")),
        ]:
            heat = Heat(b)
            for k, z in nets.items():
                u = charges(k)[j] * I
                if not u.any():
                    continue
                r = z.evaluate(u, c, heat.deposit)
                J, l, x, y = r["peak"]
                hot.append(
                    dict(
                        board=name,
                        case=tag,
                        state=labels[j],
                        path=k,
                        cu_mW=r["cu_mW"],
                        barrel_mW=r["via_mW"],
                        max_face_A_mm2=J,
                        layer=l,
                        x_mm=x,
                        y_mm=y,
                    )
                )
                for v, vi, vl in zip(z.vias, r["vi"], r["vl"]):
                    x, y, d, w, n = v
                    a = barrel(d, c)
                    voltage = np.ptp(
                        np.cumsum(
                            np.r_[0, vi * np.array(c["gap_fraction"]) * rho(c) * t / a]
                        )
                    )
                    vias.append(
                        dict(
                            board=name,
                            case=tag,
                            state=labels[j],
                            net=n,
                            x_mm=x,
                            y_mm=y,
                            drill_mm=d,
                            peak_A=max(abs(vi)),
                            J_A_mm2=max(abs(vi)) / a,
                            loss_mW=vl.sum(),
                            span_mV=voltage,
                            over_loss=vl.sum() > c["barrel_loss_mW"],
                            over_drop=voltage > c["via_drop_mV"],
                            **{f"I{r}{r+1}_A": a0 for r, a0 in enumerate(vi)},
                        )
                    )
            if abs(heat.q.sum() * 1000 - W[j]) > 1e-4 * W[j]:
                raise ValueError("deposit")
            for h in c["h_W_m2K"]:
                for sheet in (
                    [c["sheet_W_K"] * 0.5, c["sheet_W_K"], c["sheet_W_K"] * 2]
                    if name == "area" and h == c["h_W_m2K"][0]
                    else [c["sheet_W_K"]]
                ):
                    f = heat.solve(sheet, h)
                    x, y = heat.coord(np.nanargmax(f))
                    therm.append(
                        dict(
                            board=name,
                            case=tag,
                            state=labels[j],
                            W=W[j] / 1000,
                            h=h,
                            sheet=sheet,
                            area_mm2=heat.area,
                            mean_K=np.nanmean(f),
                            max_K=np.nanmax(f),
                            above_limit=np.nanmax(f) > c["rise_K"],
                            x=x,
                            y=y,
                        )
                    )
                    if h == c["h_W_m2K"][0] and sheet == c["sheet_W_K"]:
                        np.savez_compressed(
                            out / (name + "_" + tag + ".npz"),
                            rise=f,
                            power_W=heat.q,
                            origin=[heat.left * heat.step, heat.top * heat.step],
                            step=heat.step,
                        )
        if getattr(opt, "all_states", False):
            if len(boards) != 1:
                raise ValueError("one board per constrained audit")
            from .constraints import sweep

            sweep(b, nets, charges, c, bounds, states, therm, out, write)
    for key, rows in [
        ("checks", check),
        ("phase", phase),
        ("states", states),
        ("vias", vias),
        ("crowding", hot),
        ("thermal", therm),
    ]:
        save(key, rows)
    save("via_envelope", bounds)
    save(
        "sizing",
        [
            dict(group=label, **counts(i, 0.2, t * f, c))
            for label, f in [
                ("F-B", 1),
                ("F-In1", c["gap_fraction"][0]),
                ("F-In4", sum(c["gap_fraction"][:4])),
                ("B-In1", sum(c["gap_fraction"][1:])),
            ]
            for i in [I, 4 * I]
        ],
    )
    (out / "run.json").write_text(
        json.dumps(
            dict(
                settings=c,
                options=vars(opt),
                sha256={name: b["pcb_sha256"] for name, b in boards.items()},
                status="MODEL_ONLY",
            ),
            indent=2,
        )
    )
