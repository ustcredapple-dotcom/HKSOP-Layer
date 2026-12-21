"""Geometry, optical replay, and failure semantics of passive fiber synthesis."""

import json
import unittest
from copy import deepcopy
from math import dist, fsum
from pathlib import Path
from xml.etree import ElementTree

from hksop.design.document import Design
from hksop.design.layout import fanout_layout, layout, svg
from hksop.design.synthesis import propose
from hksop.language import core


def fold():
    nodes = [
        dict(
            id="L",
            kind="source",
            center_mm=[20, 30],
            size_mm=[20, 20],
            ports={"out": {"angle_deg": 0, "offset_mm": [10, 0]}},
        ),
        dict(id="M", kind="mirror", size_mm=[10, 10], turn_deg=90),
        dict(
            id="D",
            kind="sensor",
            center_mm=[90, 90],
            size_mm=[20, 20],
            ports={"in": {"offset_mm": [0, -10], "angle_deg": 90}},
        ),
    ]
    edges = [
        {"from": "L.out", "to": "M", "length_mm": 60, "radius_mm": 1},
        {"from": "M", "to": "D.in", "length_mm": 50},
    ]
    return dict(board_mm=[120, 120], nodes=nodes, edges=edges)


def fiber(**requirements):
    path = (
        Path(__file__).resolve().parents[1]
        / "plugins"
        / "hksop-optics"
        / "hksop"
        / "examples"
        / "fiber.json"
    )
    spec = json.loads(path.read_text(encoding="utf-8"))
    spec["requirements"].update(requirements)
    return spec


def rule(name, op, value, use="target", **kwargs):
    return dict(use=use, lhs=name + ".power", cmp=op, rhs=value, **kwargs)


class LayoutTests(unittest.TestCase):
    def test_ports_turn_and_distance(self):
        spec = fold()
        spec["distances"] = [{"from": "L", "to": "M", "axis": "x", "distance_mm": 70}]
        result = layout(spec)
        self.assertEqual(result["state"], "pass")
        self.assertEqual(result["routes"][0]["points_mm"], [[30, 30], [90, 30]])
        self.assertEqual(result["routes"][1]["length_mm"], 50)
        spec["nodes"][1]["turn_deg"] = -90
        self.assertEqual(layout(spec)["state"], "fail")
        spec["nodes"][1]["turn_deg"] = 90
        spec["distances"][0].update(distance_mm=71, tol_mm=0.5)
        self.assertEqual(layout(spec)["state"], "fail")

    def test_reverse_search_and_obstruction(self):
        spec = fold()
        del spec["nodes"][0]["center_mm"]
        self.assertEqual(layout(spec)["state"], "pass")
        spec["nodes"].append(dict(id="X", kind="stop", size_mm=[8, 8], center_mm=[50, 35]))
        blocked = layout(spec)
        self.assertEqual(blocked["state"], "fail")
        self.assertTrue(any("obstruction" in s for s in blocked["issues"]))
        spec["nodes"][-1]["center_mm"] = [50, 36]
        self.assertEqual(layout(spec)["state"], "pass")

    def test_envelope_bounds_and_position_candidates(self):
        spec = fold()
        spec["nodes"][1]["positions_mm"] = [[20, 30], [90, 30]]
        self.assertEqual(layout(spec)["state"], "pass")
        spec["nodes"][1]["positions_mm"].pop()
        self.assertEqual(layout(spec)["state"], "fail")
        self.assertEqual(layout(dict(fold(), margin_mm=11))["state"], "fail")

    def test_budget_and_continuous_domain(self):
        self.assertEqual(layout(dict(fold(), budget=1))["state"], "unknown")
        spec = fold()
        del spec["edges"][0]["length_mm"]
        del spec["edges"][1]["length_mm"]
        spec["edges"][0].update(min_mm=50, max_mm=70)
        result = layout(dict(spec, step_mm=11))
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(layout(dict(spec, step_mm=10))["state"], "pass")

    def test_invalid_fields_are_not_ignored(self):
        for key, val in [
            ("step_mm", 0),
            ("budget", True),
            ("margin_mm", float("nan")),
            ("board_mm", [10**500, 200]),
            ("extra", 1),
            ("edges", None),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                layout(dict(fold(), **{key: val}))
        for patch in [
            {"to": "missing"},
            {"to": "L.bad"},
            {"angles_deg": []},
            {"angle_deg": -45},
            {"lengths_mm": [20]},
            {"radius_mm": -1},
        ]:
            spec = fold()
            spec["edges"][0].update(patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                layout(spec)
        invalid = fold()
        invalid["nodes"][0]["ports"]["unused"] = dict(offset_mm=[1000, 0])
        with self.assertRaises(ValueError):
            layout(invalid)

    def test_fanout_sizes_and_direction(self):
        for n in (1, 2, 3, 5):
            for steer in (True, False):
                result = fanout_layout(n, independent=True, steering=steer)
                self.assertEqual(result["state"], "pass", result)
                self.assertEqual(len(result["outputs"]), n)
                self.assertFalse(result["manufacturing_released"])
                for r in result["routes"]:
                    self.assertAlmostEqual(r["length_mm"], dist(*r["points_mm"]))
        positions = [[340, 90], [340, 190], [340, 290]]
        result = fanout_layout(
            3,
            board_mm=[350, 450],
            direction="-y",
            independent=True,
            output_positions_mm=[[x, 100] for x in (90, 190, 290)],
        )
        self.assertEqual(result["state"], "pass")
        self.assertEqual(result["outputs"][-1]["direction"], [0, -1])
        positions[2][1] += 1
        self.assertEqual(fanout_layout(3, output_positions_mm=positions)["state"], "fail")
        self.assertEqual(
            fanout_layout(3, [80, 350], independent=True, budget=1)["state"], "unknown"
        )

    def test_svg_escapes_labels(self):
        spec = fold()
        spec["nodes"][0]["id"] = "<A&B>"
        spec["edges"][0]["from"] = "<A&B>.out"
        image = svg(layout(spec))
        ElementTree.fromstring(image)
        self.assertIn("&lt;A&amp;B&gt;", image)


class SynthesisTests(unittest.TestCase):
    def check_energy(self, result):
        self.assertEqual(result.get("nominal"), "pass", result.get("trials"))
        ledger = result["power_balance"]
        accounted = fsum(
            [
                ledger["input_loss_mw"],
                *ledger["coupling_loss_mw"].values(),
                *ledger["dump_mw"].values(),
                *result["output_mw"].values(),
            ]
        )
        self.assertAlmostEqual(accounted, ledger["input_mw"])
        self.assertAlmostEqual(ledger["residual_mw"], 0)

    def test_nominal_fiber_and_round_trip(self):
        spec = fiber()
        original = deepcopy(spec)
        result = propose(spec)
        self.assertEqual(original, spec)
        self.check_energy(result)
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(result["rank"], 3)
        self.assertFalse(result["manufacturing_released"])
        self.assertAlmostEqual(result["power_balance"]["output_total_mw"], 80)
        self.assertEqual(result["unresolved"], [])
        design = Design.from_dict(json.loads(json.dumps(result["design"], allow_nan=False)))
        self.assertEqual(
            set(design.as_dict()["views"]),
            {"compiled", "analysis", "layout", "trials", "parts", "power_balance", "coupling"},
        )
        self.assertEqual(design.history[0]["document"], original["document"])
        self.assertEqual(design.view("layout")["outputs"], result["outputs"])

    def test_svg_handles_exact_decimals(self):
        result = propose(fiber(spacing_mm=99.5))
        design = Design.from_dict(result["design"])
        image = svg(design.view("layout"))
        self.assertIn("99.5 mm", image)
        ElementTree.fromstring(image)

    def test_losses_and_steering(self):
        result = propose(fiber(input_efficiency=0.9, coupling_efficiency=0.8, steering=True))
        self.check_energy(result)
        self.assertAlmostEqual(result["power_balance"]["input_loss_mw"], 10)
        self.assertAlmostEqual(result["power_balance"]["output_total_mw"], 66)
        parts = Design.from_dict(result["design"]).view("parts")
        mounts = [part for part in parts if part["kind"] == "mount"]
        self.assertEqual(len(mounts), 6)
        self.assertTrue(all(p["brand"] == "LBTEK" and p["status"] == "candidate" for p in parts))
        self.assertTrue(all(m["sku"] == "MT-AM1S5" and m["options"] == [m["sku"]] for m in mounts))

    def test_power_bound_and_contradiction(self):
        result = propose(fiber(input_efficiency=0.5))
        self.assertEqual((result["state"], result["reason"]), ("fail", "passive_power_bound"))
        spec = fiber()
        spec["document"]["constraints"].append(rule("B", "<=", 12))
        self.assertEqual(propose(spec)["reason"], "contradictory_power_bounds")
        spec["document"]["constraints"] = [
            dict(use="target", lhs=103, cmp="<=", rhs="C.power", tol=1)
        ]
        self.assertEqual(propose(spec)["reason"], "passive_power_bound")

    def test_upper_limits_and_no_dump(self):
        spec = fiber(independent_power=False)
        plain = propose(spec)
        self.check_energy(plain)
        self.assertAlmostEqual(plain["power_balance"]["output_total_mw"], 100)
        spec["document"]["constraints"] += [rule(k, "<=", 24) for k in "ABC"]
        bounded = propose(spec)
        self.check_energy(bounded)
        self.assertTrue(all(20 <= value <= 24 for value in bounded["output_mw"].values()))
        self.assertGreater(fsum(bounded["power_balance"]["dump_mw"].values()), 0)

    def test_unsupported_and_incomplete_design(self):
        spec = fiber()
        spec["document"]["vectors"]["I"]["v"]["lambda"] = 7777
        result = propose(spec)
        self.assertTrue(result["unresolved"])
        self.assertEqual(result["state"], "unknown")
        spec["document"]["meta"]["outputs"] = "free_space"
        with self.assertRaises(core.Unknown):
            propose(spec)

    def test_shared_search_budget_and_infeasible_geometry(self):
        result = propose(fiber(budget=1))
        self.assertEqual(sum(t["evaluated"] for t in result["trials"]), 1)
        self.assertEqual(result["evaluated"], 1)
        result = propose(fiber(board_mm=[100, 80]))
        self.assertEqual(result["state"], "unknown")
        self.assertNotIn("design", result)

    def test_validate_even_on_insufficient_power(self):
        for key, val in [
            ("direction", [True, 0]),
            ("steering", 1),
            ("board_mm", [450, 0]),
            ("sizes", {"M99a": [10, 10]}),
            ("output_positions_mm", [[10, 10]]),
            ("coupling_efficiency", 1.2),
            ("budget", -1),
            ("gap_mm", -2),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                propose(fiber(input_efficiency=0.1, **{key: val}))


if __name__ == "__main__":
    unittest.main()
