"""Structural and geometric checks on the exported optical logic sheet."""

import re
import unittest
from collections import Counter
from copy import deepcopy
from importlib.resources import files
from xml.etree import ElementTree as ET

from hksop.design.document import Design
from hksop.design.synthesis import propose
from hksop.drawing.logic import render
from hksop.engine.pipeline import compile_case
from hksop.language import core

SVG = "{http://www.w3.org/2000/svg}"


def example(name):
    return core.loads(
        files("hksop").joinpath("examples", name + ".json").read_text(encoding="utf-8")
    )


def recombine():
    return {
        "format": core.FORMAT,
        "id": "Recombine",
        "mode": "candidate",
        "root": "Path",
        "units": {"power": "mW"},
        "vectors": {"I": {"v": {"power": 12}}, "A": {}, "B": {}, "C": {}, "O": {}},
        "maps": {
            "Path": {"op": "group", "in": ["I"], "out": ["O"], "children": ["Join", "Arms"]},
            "Arms": {"op": "group", "in": ["I"], "out": ["A", "C"], "children": ["BS", "M"]},
            "BS": {
                "op": "bench_sampler",
                "in": ["I"],
                "out": ["A", "B"],
                "params": {"fields": ["power"], "reflectance": 0.25},
            },
            "M": {"op": "bench_mirror", "in": ["B"], "out": ["C"], "params": {"fields": ["power"]}},
            "Join": {
                "op": "expr",
                "in": ["A", "C"],
                "out": ["O"],
                "expr": {"O.power": ["+", "A.power", "C.power"]},
            },
        },
    }


class LogicDrawingTests(unittest.TestCase):
    def checked(self, doc):
        before = deepcopy(doc)
        xml = render(doc)
        self.assertEqual(xml, render(doc))
        self.assertEqual(doc, before)
        root = ET.fromstring(xml)
        self.assertEqual(root.tag, SVG + "svg")
        self.assertIsNone(root.find(".//" + SVG + "script"))
        self.assertNotIn("href=", xml)
        width, height = int(root.get("width")), int(root.get("height"))
        self.assertEqual(root.get("viewBox"), f"0 0 {width} {height}")
        leaves = Counter(core.topology(doc))
        self.assertEqual(Counter(g.get("data-map") for g in root.findall("*[@data-map]")), leaves)
        boundary = doc["maps"][doc["root"]]
        self.assertEqual(
            Counter(g.get("data-port") for g in root.findall("*[@data-port]")),
            Counter(boundary["in"] + boundary["out"]),
        )
        boxes = []
        for block in root.findall("*[@transform]"):
            x, y = map(
                int, re.fullmatch(r"translate\((\d+) (\d+)\)", block.get("transform")).groups()
            )
            half = int(block.find(SVG + "rect").get("height")) // 2
            self.assertTrue(
                70 <= x <= width - 70 and 76 + half + 39 <= y <= height - 53 - half - 39
            )
            # Two 140 px label widths or both vertical icon and label clearances must fit.
            for a, b, h in boxes:
                self.assertTrue(abs(x - a) >= 140 or abs(y - b) >= h + half + 80)
            boxes.append((x, y, half))
        return xml

    def test_unresolved_intent_distinguishes_goals_from_measured_power(self):
        xml = self.checked(example("fiber")["document"])
        self.assertIn("1 UNRESOLVED", xml)
        self.assertIn("399 nm · 100 mW", xml)
        self.assertEqual(xml.count(">Goal ≥ 20 mW<"), 3)

    def test_real_proposal_preserves_nested_maps_and_dump_branches(self):
        design = propose(example("fiber"))["design"]
        xml = self.checked(design["document"])
        self.assertEqual(render(design), xml)
        self.assertIn("Polarizing splitter", xml)
        self.assertIn("Half-wave plate", xml)
        self.assertIn("Termination", xml)
        self.assertIn(">T<", xml)
        self.assertIn(">R<", xml)

    def test_repeated_hardware_and_compiled_operation_bindings(self):
        doc = example("double_pass")["document"]
        for graph in (doc, compile_case(doc, ["bench@1"])):
            xml = self.checked(graph)
            self.assertIn("A1 · 1/2", xml)
            self.assertIn("A1 · 2/2", xml)
            self.assertIn("L1 · 2/2", xml)
            self.assertIn("80 MHz · 0.5 W", xml)
            self.assertEqual(xml.count(">100 mm<"), 4)

    def test_nested_asymmetric_split_and_merge(self):
        doc = recombine()
        xml = self.checked(doc)
        self.assertIn("Path / Arms / BS", xml)
        self.assertIn("Combine", xml)
        self.assertEqual(xml, render(Design(doc).document))

    def test_single_map_and_hostile_metadata(self):
        doc = example("fiber")["document"]
        doc["maps"]["F"]["op"] = "custom</text><script>alert(1)</script>"
        doc["maps"]["F"]["hardware"] = '"/><image x="'
        doc["meta"]["note"] = "PRIVATE_NOTE_DO_NOT_DISPLAY"
        xml = self.checked(doc)
        self.assertIn("&lt;script&gt;", xml)
        self.assertNotIn("PRIVATE_NOTE_DO_NOT_DISPLAY", xml)
        self.assertNotIn("<image", xml)

    def test_shared_input_and_explicit_sinks(self):
        doc = {
            "format": core.FORMAT,
            "id": "Observers",
            "mode": "candidate",
            "root": "Root",
            "vectors": {"Signal": {"shared": True}},
            "maps": {
                "Root": {"op": "group", "in": ["Signal"], "out": [], "children": ["S", "T"]},
                "S": {"op": "expr", "in": ["Signal"], "out": [], "expr": {}},
                "T": {"op": "expr", "in": ["Signal"], "out": [], "expr": {}},
            },
        }
        self.assertEqual(self.checked(doc).count('data-vector="Signal"'), 2)
        doc["vectors"]["Signal"]["shared"] = False
        with self.assertRaises(ValueError):
            render(doc)

    def test_reject_invalid_group_boundary(self):
        doc = recombine()
        doc["maps"]["Arms"]["out"] = ["A", "B"]
        with self.assertRaises(ValueError):
            render(doc)
