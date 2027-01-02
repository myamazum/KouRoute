"""Draw three small placed boards to try the router on.  usage: python3 make_demo.py OUT_DIR

Everything (footprints, netlist, placement) is made up here for the demo; no library or product data is used.
Needs the pcbnew module of KiCad 7; the boards it makes are already in this folder.
"""
import json
import os
import sys

import pcbnew

MM = pcbnew.FromMM


def V(x, y):
    return pcbnew.VECTOR2I(MM(x), MM(y))


class Demo:
    def __init__(self, w, h, layers):
        self.b, self.w, self.h = pcbnew.BOARD(), w, h
        self.b.SetCopperLayerCount(layers)
        for p, q in (((0, 0), (w, 0)), ((w, 0), (w, h)), ((w, h), (0, h)), ((0, h), (0, 0))):
            s = pcbnew.PCB_SHAPE(self.b)
            s.SetShape(pcbnew.SHAPE_T_SEGMENT)
            s.SetLayer(pcbnew.Edge_Cuts)
            s.SetWidth(MM(0.1))
            s.SetStart(V(*p))
            s.SetEnd(V(*q))
            self.b.Add(s)

    def net(self, name):
        n = self.b.FindNet(name)
        if n is None:
            n = pcbnew.NETINFO_ITEM(self.b, name)
            self.b.Add(n)
        return n

    def part(self, ref, x, y, pads, nets, rot=0, back=False):
        """pads: [(number, x, y, w, h, drill or None)], nets: {number: net}"""
        f = pcbnew.FOOTPRINT(self.b)
        f.SetReference(ref)
        f.Reference().SetVisible(False)
        f.Value().SetVisible(False)
        for num, px, py, pw, ph, drill in pads:
            p = pcbnew.PAD(f)
            p.SetNumber(str(num))
            p.SetSize(V(pw, ph))
            if drill is None:
                p.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
                p.SetShape(pcbnew.PAD_SHAPE_RECT)
                p.SetLayerSet(p.SMDMask())
            elif num == "":
                p.SetAttribute(pcbnew.PAD_ATTRIB_NPTH)
                p.SetShape(pcbnew.PAD_SHAPE_CIRCLE)
                p.SetDrillSize(V(drill, drill))
                p.SetLayerSet(p.UnplatedHoleMask())
            else:
                p.SetAttribute(pcbnew.PAD_ATTRIB_PTH)
                p.SetShape(pcbnew.PAD_SHAPE_CIRCLE)
                p.SetDrillSize(V(drill, drill))
                p.SetLayerSet(p.PTHMask())
            if hasattr(p, "SetPos0"):               # KiCad 7
                p.SetPos0(V(px, py))
            p.SetPosition(V(px, py))
            if str(num) in nets:
                p.SetNet(self.net(nets[str(num)]))
            f.Add(p)
        self.b.Add(f)
        f.SetPosition(V(x, y))
        f.SetOrientationDegrees(rot)
        if back:
            f.Flip(V(x, y), getattr(pcbnew, "FLIP_DIRECTION_TOP_BOTTOM", False))

    def save(self, folder, name, clearance, power, diff=()):
        path = os.path.join(folder, name + ".kicad_pcb")
        pcbnew.SaveBoard(path, self.b)
        base = {"bus_width": 12, "line_style": 0, "wire_width": 6, "diff_pair_gap": 0.25, "diff_pair_via_gap": 0.25,
                "diff_pair_width": 0.2, "microvia_diameter": 0.3, "microvia_drill": 0.1, "clearance": clearance,
                "via_diameter": 0.5, "via_drill": 0.25,
                "pcb_color": "rgba(0, 0, 0, 0.000)", "schematic_color": "rgba(0, 0, 0, 0.000)"}
        rules = {"min_clearance": clearance, "min_track_width": 0.127, "min_copper_edge_clearance": 0.3,
                 "min_hole_clearance": 0.2, "min_hole_to_hole": 0.25, "min_through_hole_diameter": 0.2,
                 "min_via_diameter": 0.45, "min_via_annular_width": 0.1, "min_resolved_spokes": 1, "min_connection": 0.0}
        pro = {"board": {"design_settings": {"rules": rules}},
               "meta": {"filename": name + ".kicad_pro", "version": 1},
               "net_settings": {"classes": [dict(base, name="Default", track_width=0.15),
                                            dict(base, name="Power", track_width=0.3)],
                                "meta": {"version": 3},
                                "netclass_patterns": [{"netclass": "Power", "pattern": n} for n in power]}}
        if diff:
            pro["net_settings"]["classes"].append(dict(base, name="Diff", track_width=0.15, diff_pair_width=0.15, diff_pair_gap=0.15, diff_pair_via_gap=0.2))
            pro["net_settings"]["netclass_patterns"] += [{"netclass": "Diff", "pattern": n} for n in diff]
        with open(os.path.join(folder, name + ".kicad_pro"), "w") as f:
            json.dump(pro, f, indent=1)
        print(path)


def quad(n, pitch, span, pw, pl, ep):
    """n pins per side, counter-clockwise from the top left, plus an exposed pad"""
    out, k = [], 1
    a = (n - 1) * pitch / 2
    for side in range(4):
        for i in range(n):
            t = -a + i * pitch
            x, y, w, h = [(-span, t, pl, pw), (t, span, pw, pl), (span, -t, pl, pw), (-t, -span, pw, pl)][side]
            out.append((k, x, y, w, h, None))
            k += 1
    return out + [(k, 0, 0, ep, ep, None)]


def dual(n, pitch, span, pw, pl):
    a = (n / 2 - 1) * pitch / 2
    return [(k + 1, -span, -a + k * pitch, pl, pw, None) for k in range(n // 2)] + \
           [(n // 2 + k + 1, span, a - k * pitch, pl, pw, None) for k in range(n // 2)]


def row(n, pitch, w, h, drill=None):
    a = (n - 1) * pitch / 2
    return [(k + 1, -a + k * pitch, 0, w, h, drill) for k in range(n)]


CHIP = [(1, -0.48, 0, 0.56, 0.62, None), (2, 0.48, 0, 0.56, 0.62, None)]
HOLE = [("", 0, 0, 2.2, 2.2, 2.2)]


def two(a, c):
    return {"1": a, "2": c}


def four_layer(folder):
    d = Demo(34, 26, 4)
    # a made-up 48-pin controller
    u1 = {}
    left = ["+3V3", "SPI_SCK", "SPI_MOSI", "SPI_MISO", "CS_IMU", "INT_IMU", "I2C_SDA", "I2C_SCL", "ADC0", "ADC1", "ADC2", "+3V3"]
    bottom = ["PWM0", "PWM3", "PWM1", "PWM5", "PWM2", "PWM4", "GND", "+3V3", "IO0", "IO3", "IO1", "IO2"]
    right = ["UART_TX", "UART_RX", "NRST", "BOOT", "XIN", "XOUT", "+3V3", "SWCLK", "SWDIO", "LED_A", "LED_B", "+3V3"]
    top = ["F_CS", "F_CLK", "F_D0", "F_D1", "F_D2", "F_D3", "CAM0", "CAM2", "CAM1", "CAM3", "CAM5", "CAM4"]
    for k, n in enumerate(left + bottom + right + top):
        u1[str(k + 1)] = n
    u1["49"] = "GND"
    d.part("U1", 17, 13, quad(12, 0.5, 3.45, 0.25, 0.8, 5.0), u1)
    d.part("U2", 24.5, 5.4, dual(8, 1.27, 2.7, 0.6, 1.5),
           dict(zip("12345678", ["F_CS", "F_D1", "F_D2", "GND", "F_D0", "F_CLK", "F_D3", "+3V3"])))
    d.part("U3", 6.6, 12.2, dual(14, 0.65, 2.2, 0.35, 1.0),
           {"1": "+3V3", "2": "GND", "3": "CS_IMU", "4": "SPI_MISO", "5": "GND", "6": "INT_IMU", "8": "+3V3",
            "10": "SPI_SCK", "11": "GND", "13": "SPI_MOSI", "14": "I2C_SDA", "7": "I2C_SCL"}, rot=90)
    d.part("U4", 29.3, 13.5, dual(6, 0.95, 1.35, 0.6, 1.1),
           {"1": "VIN", "2": "GND", "3": "VIN", "4": "FB", "6": "+3V3", "5": "GND"})
    d.part("J1", 17, 23.6, row(12, 2.54, 1.6, 1.6, 0.9),
           dict(zip([str(k) for k in range(1, 13)],
                    ["VIN", "GND", "PWM5", "PWM0", "IO2", "PWM2", "PWM4", "PWM1", "IO0", "PWM3", "IO1", "GND"])))
    d.part("J2", 12.2, 2.2, row(12, 1.0, 0.6, 1.8),
           dict(zip([str(k) for k in range(1, 13)],
                    ["GND", "CAM3", "CAM0", "CAM4", "CAM1", "CAM5", "CAM2", "GND", "I2C_SCL", "I2C_SDA", "+3V3", "GND"])))
    d.part("J3", 32, 18.8, row(4, 1.27, 0.7, 1.8), dict(zip("1234", ["UART_RX", "UART_TX", "GND", "+3V3"])), rot=90)
    d.part("J4", 2.3, 19.2, row(6, 1.0, 0.6, 1.8), dict(zip("123456", ["SWDIO", "+3V3", "SWCLK", "NRST", "ADC0", "GND"])), rot=270)
    d.part("Y1", 23.6, 13.9, [(1, -0.95, 0.75, 1.0, 0.8, None), (2, 0.95, 0.75, 1.0, 0.8, None),
                             (3, 0.95, -0.75, 1.0, 0.8, None), (4, -0.95, -0.75, 1.0, 0.8, None)],
           {"1": "XIN", "2": "GND", "3": "XOUT", "4": "GND"}, rot=90)
    chips = [("C1", 11.7, 9.2, 90, "+3V3", "GND"), ("C2", 12.0, 17.0, 90, "+3V3", "GND"), ("C3", 18.6, 18.9, 0, "+3V3", "GND"),
             ("C4", 21.9, 10.2, 0, "+3V3", "GND"), ("C5", 22.0, 17.4, 0, "+3V3", "GND"), ("C6", 26.3, 16.8, 90, "XIN", "GND"),
             ("C7", 26.0, 10.7, 90, "XOUT", "GND"), ("C8", 28.8, 9.6, 0, "VIN", "GND"), ("C9", 29.3, 17.0, 90, "+3V3", "GND"),
             ("R1", 24.4, 19.3, 0, "NRST", "+3V3"), ("R2", 24.4, 20.6, 0, "BOOT", "GND"), ("R3", 9.0, 7.0, 0, "I2C_SDA", "+3V3"),
             ("R4", 9.0, 5.7, 0, "I2C_SCL", "+3V3"), ("R5", 31.2, 9.6, 90, "FB", "GND"), ("R6", 32.6, 12.0, 90, "+3V3", "FB"),
             ("R7", 6.9, 18.2, 0, "ADC1", "VIN"), ("R8", 6.9, 19.6, 0, "ADC1", "GND"), ("R9", 9.8, 18.2, 0, "ADC2", "+3V3"),
             ("R10", 9.8, 19.6, 0, "ADC2", "GND"), ("R11", 27.4, 19.3, 0, "LED_A", "LA"), ("R12", 27.4, 20.6, 0, "LED_B", "LB"),
             ("D1", 30.4, 2.4, 0, "LA", "GND"), ("D2", 30.4, 4.2, 0, "LB", "GND"), ("C10", 30.4, 6.0, 0, "+3V3", "GND")]
    for ref, x, y, rot, a, c in chips:
        d.part(ref, x, y, CHIP, two(a, c), rot)
    d.part("C11", 17, 14.6, CHIP, two("+3V3", "GND"), 0, back=True)
    d.part("C12", 17, 11.4, CHIP, two("+3V3", "GND"), 0, back=True)
    d.part("H1", 2.3, 2.4, HOLE, {})
    d.part("H2", 2.3, 8.0, HOLE, {})
    d.save(folder, "demo_4layer", 0.127, ["VIN"])


def two_layer(folder):
    d = Demo(30, 22, 2)
    io = ["VCC", "SDA", "SCL", "RX", "TX", "A0", "A1", "GND", "L4", "L2", "L3", "L1", "BTN", "GND"]
    d.part("U1", 13, 11, dual(14, 1.27, 2.7, 0.6, 1.6), {str(k + 1): n for k, n in enumerate(io)})
    d.part("J1", 2.4, 11, row(6, 2.54, 1.6, 1.6, 0.9), dict(zip("123456", ["VCC", "RX", "SCL", "TX", "SDA", "GND"])), rot=270)
    d.part("J2", 13.5, 2.4, row(4, 2.54, 1.6, 1.6, 0.9), dict(zip("1234", ["A1", "VCC", "GND", "A0"])))
    for k in range(4):
        d.part("R%d" % (k + 1), 20.5, 5 + 3.4 * k, CHIP, two("L%d" % (k + 1), "K%d" % (k + 1)))
        d.part("D%d" % (k + 1), 25.5, 5 + 3.4 * k, CHIP, two("K%d" % (k + 1), "GND"))
    d.part("C1", 8.6, 4.6, CHIP, two("VCC", "GND"), 90)
    d.part("R5", 7.4, 18.5, CHIP, two("SDA", "VCC"))
    d.part("R6", 7.4, 20.0, CHIP, two("SCL", "VCC"))
    d.part("SW1", 17.5, 19.4, [(1, -2.2, 0, 1.4, 1.6, None), (2, 2.2, 0, 1.4, 1.6, None)], two("BTN", "GND"))
    d.save(folder, "demo_2layer", 0.15, ["VCC"])


PAIRS = ["USB_D*", "CSI_*", "TX*", "RX*"]


def pairs(folder):
    """Seven differential pairs: USB through a protection part, a camera with equal lengths, a link with capacitors in series; and a card"""
    d = Demo(44, 32, 4)
    left = ["+3V3", "CSI_D0_N", "CSI_D0_P", "GND", "CSI_CK_N", "CSI_CK_P", "GND", "CSI_D1_N", "CSI_D1_P", "GND", "SDA", "SCL"]
    bottom = ["+3V3", "USB_D-", "USB_D+", "GND", "IO0", "IO1", "IO2", "IO3", "GND", "IO4", "IO5", "+3V3"]
    right = ["GND", "RX_N", "RX_P", "GND", "TX_N", "TX_P", "GND", "XIN", "XOUT", "IO6", "IO7", "+3V3"]
    top = ["SD_CK", "SD_CMD", "SD_D0", "SD_D1", "SD_D2", "SD_D3", "GND", "IO8", "IO9", "IO10", "IO11", "+3V3"]
    d.part("U1", 22, 15, quad(12, 0.5, 3.45, 0.25, 0.8, 5.0), dict({str(k + 1): n for k, n in enumerate(left + bottom + right + top)}, **{"49": "GND"}))
    cam = ["+3V3", "SDA", "SCL", "GND", "CSI_D1_P", "CSI_D1_N", "GND", "CSI_CK_P", "CSI_CK_N", "GND", "CSI_D0_P", "CSI_D0_N", "GND", "GND", "GND"]
    d.part("J2", 2.5, 15, row(15, 0.5, 0.3, 1.2), {str(k + 1): n for k, n in enumerate(cam)}, rot=90)
    usb = ["GND", "VBUS", "USB_D-", "USB_D+", "USB_D-", "USB_D+", "VBUS", "GND"]
    d.part("J1", 15, 29.5, row(8, 0.5, 0.3, 1.1), {str(k + 1): n for k, n in enumerate(usb)})
    d.part("U3", 16, 24.5, dual(6, 0.95, 1.35, 0.6, 1.1),
           {"1": "USB_D-", "2": "GND", "3": "USB_D+", "4": "USB_D+", "5": "VBUS", "6": "USB_D-"}, rot=90)
    link = ["GND", "TXC_P", "TXC_N", "GND", "RX_P", "RX_N", "GND"]
    d.part("J3", 41, 15, row(7, 0.8, 0.4, 1.4), {str(k + 1): n for k, n in enumerate(link)}, rot=270)
    d.part("U4", 32, 4.5, dual(8, 1.27, 2.7, 0.6, 1.5),
           dict(zip("12345678", ["SD_D2", "SD_D3", "SD_CMD", "GND", "SD_D1", "SD_D0", "SD_CK", "+3V3"])))
    d.part("J4", 31, 29, row(12, 2.0, 1.4, 1.4, 0.8),
           {str(k + 1): n for k, n in enumerate(["IO0", "IO1", "IO2", "IO3", "GND", "IO4", "IO5", "IO6", "IO7", "IO8", "IO9", "IO10"])})
    for ref, x, y, a, c in [("C1", 31, 12.2, "TX_P", "TXC_P"), ("C2", 31, 13.4, "TX_N", "TXC_N"), ("R1", 10, 6, "SDA", "+3V3"),
                            ("R2", 10, 8, "SCL", "+3V3"), ("R3", 15, 5, "IO11", "GND"), ("C3", 17, 8, "+3V3", "GND"),
                            ("C4", 26.5, 21.5, "+3V3", "GND"), ("C5", 28, 9.5, "+3V3", "GND"), ("C6", 14, 11, "+3V3", "GND")]:
        d.part(ref, x, y, CHIP, two(a, c))
    d.part("Y1", 34, 19, [(1, -0.95, 0, 1.0, 0.8, None), (2, 0.95, 0, 1.0, 0.8, None)], two("XIN", "XOUT"))
    d.save(folder, "demo_pairs", 0.127, ["VBUS"], PAIRS)


if __name__ == "__main__":
    folder = sys.argv[1] if len(sys.argv) > 1 else "."
    os.makedirs(folder, exist_ok=True)
    {"2": two_layer, "4": four_layer, "pairs": pairs}[sys.argv[2]](folder) if len(sys.argv) > 2 else [os.system(
        '"%s" "%s" "%s" %s' % (sys.executable, os.path.abspath(__file__), folder, n)) for n in ("4", "2", "pairs")]
