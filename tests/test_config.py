"""Examples and invalid settings for the built-in router."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute import config


class Settings(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.file = Path(temp.name) / "settings.json"

    def check_bad(self, raw):
        self.file.write_text(raw, encoding="utf-8")
        with self.assertRaises(config.ConfigError, msg=raw):
            config.load(self.file)

    def test_ambiguous_or_wrong_shape(self):
        for data in ('null', '[]', '{"cycles":1,"cycles":2}', '{"router":{"history":1,"history":2}}',
                     '{"margin_mm":1e999}', '{"grid_mm":NaN}', '{"net_rules":[{}]}', '{"pours":[true]}'):
            self.check_bad(data)

    def test_domain(self):
        for key, value in [("grid_mm", 0), ("cycles", False), ("cycles", 0), ("margin_mm", -1),
                           ("via_in_pad", "false"), ("router", {"max_expand": 0}), ("router", 42),
                           ("router", {"iterations": 1.5}), ("router", {"greedy": "yes"}),
                           ("planes", {"GND": []}), ("routing_layers", "F.Cu"), ("skip_nets", [42]),
                           ("layer_cost", {"F.Cu": 0.5}), ("net_rules", [{"nets": "*", "width": -1}]),
                           ("pours", [{"net": "GND", "layers": ["B.Cu"], "pads": "bad"}]),
                           ("pours", [{"net": "GND"}])]:
            self.check_bad(json.dumps({key: value}))

    def test_upstream_settings(self):
        for bad in ({"pad_vias": [None]}, {"pad_vias": [{"pitch": 0}]},
                    {"pad_vias": [{"drill": "1"}]}, {"neck_mm": -1},
                    {"place": {"marks": "bad"}}, {"router": {"patience": False}}):
            self.check_bad(json.dumps(bad))
        settings = {"pad_vias": [{"pitch": 1.2}], "neck_mm": 0, "router": {"patience": 0},
                    "place": {"marks": "stay", "wide": [{"nets": "SW", "parts": ["Q*"],
                                                          "width": 2, "side": "both"}]}}
        self.file.write_text(json.dumps(settings))
        cfg = config.load(self.file)
        for key in settings:
            if isinstance(settings[key], dict):
                self.assertLessEqual(settings[key].items(), cfg[key].items())
            else:
                self.assertEqual(cfg[key], settings[key])

    def test_pairs_and_match(self):
        for bad in ({"pairs": None}, {"pairs": [True]}, {"pairs": [{}]},
                    {"pairs": [{"nets": "USB*", "gap": True}]},
                    {"pairs": [{"nets": "USB*", "layers": "F.Cu"}]},
                    {"pairs": [{"nets": "USB*", "width": 0}]},
                    {"match": [{"nets": [], "within": 0.3}]},
                    {"match": [{"nets": "CSI*", "within": -0.3}]}):
            self.check_bad(json.dumps(bad))
        cfg = config.load(ROOT / "examples" / "demo_pairs.json")
        self.assertEqual(len(cfg["pairs"]), 1)
        self.assertEqual(len(cfg["match"]), 2)

    def test_placement(self):
        for value in (None, {"center": [0]}, {"gap_mm": -1}, {"mirror": "yy"},
                      {"near": [{"part": "C1"}]}, {"keepouts": [{"side": "B", "box": [1, 2, 3, "4"]}]}):
            self.check_bad(json.dumps({"place": value}))

    def test_large_placement(self):
        for value in ({"large": True}, {"at": [{"part": "J1", "x": 1, "y": 2, "angle": 45}]},
                      {"at": [{"part": "J1", "x": True, "y": 2}]},
                      {"apart": [{"part": "L*", "from": "Y*", "mm": -1}]},
                      {"short": [{"nets": "SW", "weight": False}]},
                      {"wide": [{"nets": "MOTOR", "parts": ["Q*"], "width": 2, "side": "In1"}]},
                      {"wide": [{"nets": "SW", "parts": ["Q*"], "width": 0}]}):
            self.check_bad(json.dumps({"place": value}))

    def test_existing_examples(self):
        for name in ("demo_2layer", "demo_4layer", "kouesc_hard/kouesc_hard", "kouesc_hard/kouesc_hard_all"):
            self.assertGreater(config.load(ROOT / "examples" / (name + ".json"))["grid_mm"], 0)
        self.file.write_text('{"_note": "ignored", "net_rules": [{"nets":"*", "_note":"ok"}]}')
        self.assertEqual(config.load(self.file)["router"], config.DEFAULTS["router"])


if __name__ == "__main__":
    unittest.main()
