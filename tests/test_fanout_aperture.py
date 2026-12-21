"""Per-station optical screening and closed-loop envelope changes."""

import json
import unittest
from copy import deepcopy
from fractions import Fraction as Q
from importlib.resources import files
from math import cos, dist, radians

from hksop.design.document import Design
from hksop.design.synthesis import propose
from hksop.language import core
from hksop.library import aperture
from hksop.library.catalog import catalog
from hksop.tools import run


def fiber(radius=None, **overrides):
    doc = core.loads(files("hksop").joinpath("examples", "fiber.json").read_text(encoding="utf-8"))
    doc["document"]["vectors"]["I"]["v"]["lambda"] = 532
    if radius is not None:
        doc["requirements"]["aperture"] = {"radius_mm": radius}
    doc["requirements"].update({"steering": False, **overrides})
    return doc


def view(result, stage):
    return core.loads(core.dumps(Design.from_dict(result["design"]).view(stage)))


class ApertureFanout(unittest.TestCase):
    def test_legacy_and_unknown_beam_radius(self):
        req = fiber()
        req["document"]["vectors"]["I"]["v"]["lambda"] = 399
        req["requirements"].update(radius_mm=0.1, sizes={"TURN": [1, 1]})
        result = propose(req)
        self.assertEqual(result["aperture"]["state"], "unknown")
        self.assertEqual(result["aperture"]["model"], "unspecified")
        self.assertIn("PBS24-399", [p["sku"] for p in view(result, "parts")])
        turn = next(p for p in view(result, "layout")["parts"] if p["id"] == "TURN")
        self.assertGreaterEqual(min(turn["size_mm"]), 25.4)

    def test_optical_format_changes_with_radius_and_incidence(self):
        for w, expected in (
            (1, ("BDM05-A", "MT-AM05S5", "SAHWP13-325-1200-M", "PBS22-532")),
            (3, ("BDM1-A", "MT-AM1S5", "SAHWP13-325-1200-M", "PBS22-532")),
            (4, ("BDM1-A", "MT-AM1S5", "SAHWP25-325-1200-M", "PBS641")),
            (6, ("BDM2-A", "MT-AM2S5", "SAHWP25-325-1200-M", "PBS641")),
        ):
            with self.subTest(radius=w):
                req = fiber(w)
                original = deepcopy(req)
                result = propose(req)
                self.assertEqual(req, original)
                self.assertEqual(result["nominal"], "pass")
                self.assertIs(result["manufacturing_released"], False)
                stations = result["aperture"]["stations"]
                turn = stations["TURN"]
                self.assertEqual(turn["incidence_deg"], 45)
                self.assertEqual(stations["P1"]["incidence_deg"], 0)
                self.assertEqual(
                    (turn["sku"], turn["mount"], stations["H1"]["sku"], stations["P1"]["sku"]),
                    expected,
                )
                self.assertGreater(turn["projected_clear_mm"], 3 * w)
                self.assertTrue(result["aperture"]["layout_stable"])
                self.assertEqual(result["rank"], 3)
                self.assertAlmostEqual(result["power_balance"]["residual_mw"], 0)
                self.assertAlmostEqual(result["output_mw"]["C"], 80 / 3)

    def test_no_proxy_in_default_shortlist_with_or_without_beam_spec(self):
        table = catalog()
        for radius in (None, 3):
            req = fiber(radius, steering=True, board_mm=[350, 450])
            req["sku_order"] = ["BDM1-A"]
            parts = view(propose(req), "parts")
            mounts = [p for p in parts if p["kind"] == "mount"]
            self.assertGreaterEqual(len(mounts), 6)
            for m in mounts:
                self.assertEqual(m["brand"], "LBTEK")
                self.assertIn(m["sku"], m["options"])
                self.assertNotIn("proxy", m)
                self.assertTrue(all(table[k]["brand"] == "LBTEK" for k in m["options"]))

    def test_legacy_steering_mount_still_requires_matching_size(self):
        req = fiber(steering=True)
        req["sku_order"] = ["LOUC2-DL", "LOUC1-LL"]
        mounts = [p for p in view(propose(req), "parts") if p["kind"] == "mount"]
        self.assertEqual(len(mounts), 6)
        for mount in mounts:
            self.assertEqual(mount["sku"], "LOUC1-LL")
            self.assertEqual(mount["proxy"], "MT-AM1S5")
            self.assertNotIn("LOUC2-DL", mount["options"])

    def test_strict_threshold_and_tighter_per_surface_loss(self):
        cutoff = 11.43 * cos(radians(45)) / 3
        turn = propose(fiber(cutoff))["aperture"]["stations"]["TURN"]
        self.assertEqual(turn["candidates"]["BDM05-A"]["state"], "fail")
        self.assertEqual(turn["sku"], "BDM1-A")
        result = propose(fiber(aperture={"radius_mm": 2, "max_loss": 0.00001}))
        summary = result["aperture"]
        self.assertGreater(summary["factor"], 1.5)
        self.assertEqual(summary["stations"]["TURN"]["sku"], "BDM1-A")
        for station in summary["stations"].values():
            if station["state"] == "pass":
                self.assertLessEqual(station["loss_upper_bound"], 0.00001)

    def test_unverified_clear_diameter_is_not_outer_diameter(self):
        result = propose(fiber(1))
        parts = {p["instance"]: p for p in view(result, "parts")}
        self.assertEqual(result["aperture"]["state"], "unknown")
        self.assertIn("F1", result["aperture"]["unverified"])
        self.assertIsNone(parts["F1"]["sku"])
        self.assertFalse(parts["F1"]["options"])
        self.assertTrue(parts["F1"]["unverified_options"])
        self.assertEqual(parts["F1"]["aperture"]["state"], "unknown")

    def test_body_can_only_exclude_an_undocumented_opening(self):
        result = propose(fiber(4))  # Strictly more than 12 mm clear diameter required.
        details = result["aperture"]["stations"]["F1"]
        self.assertEqual(details["state"], "unknown")
        self.assertIsNone(details["sku"])
        self.assertTrue(details["candidates"])
        for option in details["candidates"].values():
            self.assertEqual(option["state"], "fail")
            self.assertIsNone(option["clear_mm"])
            self.assertEqual(option["outside_mm"], 12)
        coupler = next(p for p in view(result, "parts") if p["instance"] == "F1")
        self.assertFalse(coupler["unverified_options"])
        self.assertFalse(coupler["options"])

    def test_document_alone_replays_exact_limits_and_installed_skus(self):
        req = fiber(aperture={"radius_mm": Q(7, 3), "max_loss": Q(1, 1001)}, steering=True)
        result = propose(req)
        doc = json.loads(json.dumps(result, allow_nan=False))["design"]["document"]
        rules = core.loads(core.dumps(doc))["maps"]["F__TURN"]["params"]["aperture"]
        self.assertEqual(rules, dict(incidence_deg=45, radius_mm=Q(7, 3), max_loss=Q(1, 1001)))
        trace = run("trace", {"document": doc})
        sizing = run("size_optics", {"document": doc})
        self.assertEqual(sizing["state"], "unknown")
        for station, expected in result["aperture"]["stations"].items():
            if expected["kind"] == "dump":
                continue  # Absorbing terminals have no bench model.
            check = trace["apertures"]["F__" + station]
            self.assertEqual(check["state"], expected["state"])
            self.assertAlmostEqual(check["radius_mm"], float(Q(7, 3)))
            self.assertAlmostEqual(check["max_loss"], float(Q(1, 1001)))
            self.assertEqual(check["incidence_deg"], expected["incidence_deg"])
            self.assertEqual(sizing["selected"][check["station"]], expected["sku"])
        doc["maps"]["F__TURN"]["hardware"] = "BDM05-A/TURN"
        reduced = run("trace", {"document": doc})
        self.assertFalse(reduced["inside_domain_and_windows"])
        self.assertEqual(reduced["apertures"]["F__TURN"]["state"], "fail")

    def test_replay_recomputes_q_after_drift_edits(self):
        result = propose(fiber(aperture={"qRe": 0, "qIm": 15, "max_loss": 0.001}))
        doc = result["design"]["document"]
        params = doc["maps"]["F__TURN"]["params"]
        self.assertNotIn("radius_mm", params["aperture"])
        trace = run("trace", {"document": doc})
        turn = trace["apertures"]["F__TURN"]
        self.assertEqual((turn["state"], turn["radius_source"]), ("pass", "q"))
        self.assertEqual(turn["max_loss"], 0.001)
        self.assertAlmostEqual(
            turn["radius_mm"], result["aperture"]["stations"]["TURN"]["radius_mm"]
        )
        doc["maps"]["F__Space_P2_to_TURN"]["params"]["length"] = 2000
        replayed = run("trace", {"document": doc})
        self.assertEqual(replayed["apertures"]["F__TURN"]["state"], "fail")
        self.assertFalse(replayed["inside_domain_and_windows"])

    def test_q_propagates_to_each_surface_after_relayout(self):
        req = fiber(aperture={"qRe": 0, "qIm": 1})
        result = propose(req)
        stations = result["aperture"]["stations"]
        self.assertGreater(result["aperture"]["passes"], 1)
        self.assertNotEqual(stations["H1"]["sku"], stations["G3H"]["sku"])
        drawing = view(result, "layout")
        beam = view(result, "analysis")["point"]["vectors"]
        cumulative = {"IN": 0}
        for leg in drawing["routes"]:
            a, b = leg["from"], leg["to"]
            length = dist(*leg["points_mm"])
            cumulative[b] = cumulative[a] + length
            self.assertAlmostEqual(stations[b]["distance_mm"], cumulative[b])
            q = beam[f"F__Into_{a}_to_{b}"]
            self.assertAlmostEqual(float(q["qRe"]), cumulative[b])
            self.assertAlmostEqual(aperture.radius_mm(q), stations[b]["radius_mm"])
            self.assertGreaterEqual(float(leg["radius_mm"]) + 1e-9, 1.5 * stations[b]["radius_mm"])
        self.assertGreater(stations["G3P"]["distance_mm"], stations["G3H"]["distance_mm"])
        self.assertEqual(set(cumulative), set(stations))
        self.assertAlmostEqual(drawing["spacing_mm"], 100)
        self.assertEqual(view(result, "aperture")["model"], "gaussian")
        auto = fiber()
        auto["document"]["vectors"]["I"]["v"].update(qRe=0, qIm=1)
        self.assertEqual(propose(auto)["aperture"], result["aperture"])
        auto["requirements"]["aperture"] = {"radius_mm": 3}
        conservative = propose(auto)["aperture"]["stations"]
        self.assertEqual(conservative["H1"]["radius_mm"], 3)
        self.assertGreater(conservative["G3H"]["radius_mm"], 3)

    def test_large_preferred_optic_resizes_board_or_falls_back(self):
        req = fiber(1, sizes={"TURN": [2, 2], "P1": [1, 1]})
        req["sku_order"] = ["BDM2-A", "PBS641", "SAHWP25-325-1200-M"]
        result = propose(req)
        report = result["aperture"]
        self.assertGreater(report["passes"], 1)
        self.assertEqual(report["stations"]["TURN"]["mount"], "MT-AM2S5")
        self.assertGreaterEqual(min(report["stations"]["TURN"]["size_mm"]), 50.8)
        self.assertGreaterEqual(min(report["stations"]["P1"]["size_mm"]), 25.4)
        req["requirements"]["board_mm"] = [160, 350]
        compact = propose(req)
        self.assertTrue(compact["aperture"]["compact_fallback"])
        self.assertEqual(compact["aperture"]["stations"]["TURN"]["sku"], "BDM05-A")
        self.assertLess(compact["evaluated"], 4096)

    def test_steering_mount_matches_and_rank_cannot_bypass_aperture(self):
        req = fiber(3, direction="-y", board_mm=[350, 450], steering=True)
        req["sku_order"] = ["BDM05-A", "MT-AM05S5", "LOUC1-LL"]
        result = propose(req)
        self.assertEqual(result["nominal"], "pass")
        parts = {p["instance"]: p for p in view(result, "parts")}
        table = catalog()
        for name, row in parts.items():
            if row["kind"] == "mirror":
                sleeve = parts[name + "Mount"]
                self.assertEqual(sleeve["sku"], "LOUC1-LL")
                self.assertFalse(sleeve["proxy_verified"])
                self.assertNotIn("BDM05-A", row["options"])
                self.assertEqual(sleeve["diameter_mm"], table[row["sku"]]["diameter_mm"])
        self.assertEqual(result["outputs"][0]["direction"], [0, -1])

    def test_insufficient_aperture_and_search_budget_are_distinct(self):
        wide = propose(fiber(8))
        self.assertNotIn("design", wide)
        self.assertNotIn("nominal", wide)
        self.assertEqual(wide["aperture"]["state"], "fail")
        self.assertIn("H1", wide["aperture"]["failed"])
        short = propose(fiber(4, budget=1))
        self.assertEqual(short["evaluated"], 1)
        self.assertFalse(short["aperture"]["layout_stable"])
        self.assertEqual(short["aperture"]["state"], "unknown")
        self.assertNotIn("design", short)

    def test_invalid_input_rejected_before_power_screening(self):
        for params in (
            {},
            {"radius_mm": -1},
            {"radius_mm": True},
            {"qRe": 1},
            {"qIm": 2},
            {"qRe": 0, "qIm": 0},
            {"radius_mm": 1, "qRe": 0, "qIm": 1},
            {"radius_mm": 1, "max_loss": 0},
            {"radius_mm": 1, "max_loss": None},
            {"radius_mm": 1, "max_loss": 1 + Q(1, 10**40)},
            {"radius_mm": 1, "max_loss": 1.1},
            {"radius_mm": 1, "other": 2},
        ):
            with self.subTest(params=params), self.assertRaises(ValueError):
                propose(fiber(input_efficiency=0.01, aperture=params))
        spec = fiber(aperture={"qRe": 0, "qIm": 1})
        spec["document"]["vectors"]["I"]["v"].update(qRe=0, qIm=2)
        with self.assertRaises(ValueError):
            propose(spec)
