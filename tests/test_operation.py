"""Synthesize named power ratios, then reuse one alignment across the experiment."""

import json
import math
import runpy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from hksop import delivery
from hksop.engine.pipeline import plain
from hksop.language import core
from hksop.library import directory
from hksop.tools import run

EXAMPLES = Path(__file__).resolve().parents[1] / "docs" / "examples"


def request(name="ratio-scan"):
    return json.loads((EXAMPLES / (name + ".json")).read_text())


def layout(result):
    return plain(core.loads(core.dumps(result["design"]["views"]["layout"]["payload"])))


class OperatingPoints(unittest.TestCase):
    def test_unchanged_target_can_require_remote_recovery(self):
        check = runpy.run_path(str(EXAMPLES / "realignment.py"))["check"]
        self.assertEqual(check((), angle=False, drift=0.5)["state"], "pass")
        self.assertEqual(check((), angle=False)["state"], "fail")
        for m in ("M1", "M2"):
            self.assertEqual(check((m,), angle=False)["state"], "pass")
            self.assertEqual(check((m,))["state"], "fail")
        both = ("M1", "M2")
        r = check(both)
        self.assertEqual(r["state"], "pass")
        self.assertEqual([6 * r["policy"][m]["dx"] for m in both], [-20, 20])
        self.assertEqual(check(both, measured=False)["state"], "fail")

    def test_ratio_schedule_moves_only_changing_split_axes(self):
        for target, expected in [
            ((2, 2, 2), set()),
            ((2, 1, 1), {"H1"}),
            ((2, 1, 3), {"H2"}),
            ((1, 2, 3), {"H1", "H2"}),
        ]:
            with self.subTest(target=target):
                spec = request()
                row = dict(zip("ABC", target, strict=True))
                spec["requirements"]["ratio_scan"][1:] = [dict(reversed(row.items()))]
                result = run("propose", spec)
                self.assertEqual(result["placement"], "pass")
                self.assertEqual(result["state"], "unknown")
                self.assertFalse(result["manufacturing_released"])
                run_plan = result["ratio_scan"]
                self.assertEqual(set(run_plan["axes"]), expected)
                self.assertEqual(len(run_plan["locked"]), 14 - len(expected))
                self.assertTrue(set(run_plan["locked"]).isdisjoint(run_plan["axes"].values()))
                self.assertEqual(run_plan["nominal"], "pass")
                for shot, weights in zip(run_plan["shots"], [(1, 1, 1), target], strict=True):
                    self.assertEqual(set(shot["angles_deg"]), expected)
                    for k, w in zip("ABC", weights, strict=True):
                        self.assertAlmostEqual(shot["output_mw"][k], 72 * w / sum(weights))
                bound = layout(result)["placement"]
                self.assertEqual(bound["holes"], 60)
                for k, s in bound["stations"].items():
                    kit = directory.lookup(s["record"])["entries"]["kits"]
                    self.assertEqual(kit.get("actuation") == "motorized", k in expected)

    def test_absolute_setup_rank_does_not_schedule_motors(self):
        r = run("propose", request("standard-fiber"))
        self.assertEqual(r["power_rank"], 3)
        stations = layout(r)["placement"]["stations"]
        self.assertEqual(len(stations), 24)
        for k in ("H1", "H2", "G1H", "G2H", "G3H"):
            self.assertEqual(stations[k]["record"], "waveplate-single-05-m1")
            self.assertNotEqual(stations[k]["anchor_mm"], stations[k]["center_mm"])
        self.assertNotIn("ratio_scan", r)

    def test_dark_suffix_does_not_require_motion_or_define_polarization(self):
        p = request()
        p["document"]["constraints"] = []
        p["requirements"]["ratio_scan"] = [
            dict(A=1, B=0, C=0),
            dict(A=1, B=1, C=2),
            dict(A=1, B=0, C=0),
        ]
        scan = run("propose", p)["ratio_scan"]
        self.assertEqual(set(scan["axes"]), {"H1"})
        self.assertEqual(scan["shots"][0]["dark"], ["B", "C"])
        self.assertEqual(scan["shots"][2]["dark"], ["B", "C"])
        self.assertAlmostEqual(scan["shots"][1]["output_mw"]["C"], 36)

    def test_later_shot_violates_requirement(self):
        p = request()
        p["requirements"]["ratio_scan"][-1] = dict(A=1, B=8, C=1)
        r = run("propose", p)
        self.assertNotIn("nominal", r)
        self.assertEqual(r["state"], "unknown")
        trial = r["trials"][0]
        self.assertIn("shot 4", trial["issues"][0])
        self.assertEqual(trial["state"], "fail")
        failure = trial["counterexample"]
        self.assertEqual(failure["failed_comparisons"], [0, 2])
        self.assertAlmostEqual(failure["output_mw"]["A"], 7.2)
        self.assertAlmostEqual(failure["output_mw"]["C"], 7.2)

    def test_dual_plate_map_requires_two_registered_slots(self):
        spec = request("standard-mirror")
        spec["nodes"][1]["kind"] = "dual"
        spec["placement"]["stations"]["M"]["record"] = "waveplate-single-05-m1"
        with self.assertRaisesRegex(ValueError, "Two waveplate slots"):
            run("layout", spec)

    def test_validate_ratio_scope(self):
        p = request()
        p["requirements"]["independent_power"] = True
        self.assertIn("fixed total", run("propose", p)["reason"])
        for rows in [
            [],
            {},
            [dict(A=1, B=1)],
            [dict(A=0, B=0, C=0)],
            [dict(A=1, B=2, C=-1)],
            [dict(A=1, B=2, C=True)],
        ]:
            p = request()
            p["requirements"]["ratio_scan"] = rows
            with self.assertRaises(ValueError):
                run("propose", p)

    def test_command_table_replays_in_all_directions(self):
        for direction in ("+x", "+y", "-x", "-y"):
            p = request()
            p["requirements"].update(direction=direction, board_mm=[750, 750])
            r = run("propose", p)
            self.assertEqual(r["placement"], "pass")
            rows = r["ratio_scan"]["shots"]
            self.assertEqual(rows[0]["angles_deg"], rows[-1]["angles_deg"])
            self.assertAlmostEqual(rows[1]["angles_deg"]["H1"], 22.5)
            self.assertEqual(r["ratio_scan"]["locked"]["Split__axisH2"], 22.5)
            self.assertAlmostEqual(rows[2]["output_mw"]["A"], 14.4)

    def test_setup_and_run_use_different_available_controls(self):
        check = runpy.run_path(str(EXAMPLES / "operating_points.py"))["check"]
        summary, setup, locked, _, board = check()
        self.assertEqual((summary["holes"], summary["fixed"]), (72, 19))
        self.assertEqual((summary["setup_alignment"], summary["locked_realign"]), ("pass", "fail"))
        self.assertEqual(summary["active"], ["Split__axisH1"])
        self.assertEqual(len(summary["shots"]), 4)
        self.assertEqual(len(board["placement"]["stations"]), 18)
        for key, f in setup["factors"].items():
            self.assertEqual(f["role"], "control")
            self.assertEqual(
                locked["factors"][key]["role"], "control" if key in summary["active"] else "fixed"
            )
        # A rotated receiver plate can break PM alignment at unchanged total power.
        before = run("trace", {"document": locked})["outputs"]["A"]
        locked["factors"]["WPM1"]["value"] += 45
        after = run("trace", {"document": locked})["outputs"]["A"]
        self.assertAlmostEqual(after["power"], before["power"])
        self.assertAlmostEqual(after["s1"], -before["power"])

    def test_bundle_survives_replay(self):
        p = request()
        with TemporaryDirectory() as tmp:
            for name, data in delivery.render("propose", p, run("propose", p)).items():
                (Path(tmp) / name).write_bytes(data)
            self.assertTrue(delivery.verify(tmp, run)["verified"])
            bom = (Path(tmp) / "bom.csv").read_text()
            self.assertIn("waveplate-motorized-yxra40-r1", bom)
            self.assertIn("waveplate-single-05-m1", bom)


class Polarization(unittest.TestCase):
    def test_monitor_can_confuse_polarization_with_power(self):
        spec = request("monitor")
        for angle, readout in [(0, 0.99), (22.5, 0.7425), (45, 0.495)]:
            spec["document"]["factors"]["q"]["value"] = angle
            trace = run("trace", spec)
            powers = {k: v["power"] for k, v in trace["vectors"].items()}
            self.assertTrue(trace["comparisons"][0]["satisfied"])
            self.assertAlmostEqual(powers["Sample"], 98.01)
            self.assertAlmostEqual(powers["D1"], 1)
            self.assertAlmostEqual(powers["D2"], readout)
            self.assertAlmostEqual(powers["D2"] + powers["Reject2"], 0.99)

    @staticmethod
    def trace(incident, q, h):
        fields = ["power", "s1", "s2", "s3"]
        doc = {
            "format": "HKSOP/0.7",
            "mode": "intent",
            "id": "Polarization",
            "root": "PM",
            "vectors": {"I": {"v": dict(zip(fields, [1, *incident], strict=True))}, "O": {}},
            "maps": {
                "PM": {
                    "op": "bench_dual",
                    "in": ["I"],
                    "out": ["O"],
                    "params": dict(fields=fields, qwp=q, hwp=h, order="QWP_HWP"),
                }
            },
        }
        out = run("trace", {"document": doc})["outputs"]["O"]
        return tuple(out[k] for k in fields[1:])

    def test_known_linear_inputs_against_analytic_construction(self):
        for delta, sign in [(0, 1), (90, -1)]:
            for z in [i / 4 for i in range(-4, 5)]:
                q = delta + math.degrees(math.asin(z)) / 2
                for azimuth in range(0, 360, 30):
                    h = (azimuth + 2 * q) / 4
                    x, y, v = self.trace((sign, 0, 0), q % 180, h % 90)
                    radial = math.sqrt(1 - z * z)
                    self.assertAlmostEqual(x, radial * math.cos(math.radians(azimuth)))
                    self.assertAlmostEqual(y, radial * math.sin(math.radians(azimuth)))
                    self.assertAlmostEqual(v, z)

    def test_circular_input_only_reaches_equator(self):
        for q in range(0, 180, 15):
            for h in range(0, 90, 15):
                x, y, z = self.trace((0, 0, 1), q, h)
                self.assertAlmostEqual(z, 0)
                self.assertAlmostEqual(math.hypot(x, y), 1)
