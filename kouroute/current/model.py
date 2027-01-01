"""Pin groups and DC excitations for the bundled six-layer KouESC."""

from .mesh import Network

PH = [str(m) + x for m in range(1, 5) for x in "UVW"]


def pins(p):
    m = p[0]
    i = "UVW".index(p[1])
    return f"Q{m}{2*i+1:02}", f"Q{m}{2*i+2:02}", f"R{m}{5+9*i:02}", f"TP{m}0{i+1}"


def group(r, s):
    return [r + "." + k for k in s]


def build(b, key, h, c, uniform=False):
    ports = {}
    bridges = []
    if key == "BAT":
        nets = ["/VBAT_IN", "VBAT"]
        ports["+"] = ["TP1.1"]
        for i in range(10, 14):
            a, bp = f"R1_{i}a", f"R1_{i}b"
            ports[a] = [f"R{i}.1"]
            ports[bp] = [f"R{i}.2"]
            bridges.append((a, bp, c["battery_shunt_mohm"]))
        for p in PH:
            ports[p] = group(pins(p)[0], "56789")
        loads = [("+", p) for p in PH]
    elif key == "GND":
        nets = ["GND"]
        ports["-"] = ["TP2.1"]
        for p in PH:
            ports[p] = group(pins(p)[2], "2")
        loads = [(p, "-") for p in PH]
    else:
        p = key[-2:]
        H, L, R, T = pins(p)
        n = f"/Cell_M{p[0]}/"
        if key.startswith("SH"):
            nets = [n + "SH_" + p[1]]
            ports = {"L": group(L, "123"), "R": group(R, "1")}
            loads = [("L", "R")]
        else:
            nets = [n + "PH_" + p[1]]
            ports = {"H": group(H, "123"), "L": group(L, "56789"), "T": group(T, "1")}
            loads = [("H", "T"), ("T", "L")]
    return Network(b, nets, ports, loads, h, c, bridges, uniform)
