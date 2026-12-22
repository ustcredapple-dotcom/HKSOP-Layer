"""Regression cases for the public mounting interface and its geometry-only fallback."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from hksop import delivery
from hksop.engine.pipeline import plain
from hksop.language import core
from hksop.tools import run


def example(name):
    file = Path(__file__).resolve().parents[1] / "docs" / "examples" / f"standard-{name}.json"
    return json.loads(file.read_text(encoding="utf-8"))


def one(record, kind="mirror", **station):
    return dict(
        board_mm=[300, 250],
        nodes=[dict(id="A", kind=kind)],
        edges=[],
        placement=dict(stations={"A": dict(record=record, **station)}),
    )


MIRROR = "motor-1-45-flip-3dp-r1"


class Installation(unittest.TestCase):
    def test_mount_actuation_is_a_constraint_even_without_a_scan(self):
        spec = example("mirror")
        m = spec["placement"]["stations"]["M"]
        for record, required in [("adjustable-1-45", 0), (MIRROR, 1)]:
            m.update(record=record, motorized=required)
            self.assertEqual(run("layout", spec)["state"], "pass")
            m["motorized"] = 1 - required
            r = run("layout", spec)
            self.assertEqual(r["state"], "fail")
            self.assertIn("Actuation mismatch at M", str(r["issues"]))
        for flag in (True, 2, None, "1"):
            m["motorized"] = flag
            with self.assertRaisesRegex(ValueError, "motorized"):
                run("layout", spec)

    def test_drive_without_evidence_reserves_holes_but_never_passes(self):
        spec = one("pbs-fixed", "pbs", anchor_mm=[150, 100])
        original = run("layout", spec)
        self.assertEqual(original["state"], "pass")
        for flag in (0, 1):
            spec["placement"]["stations"]["A"]["motorized"] = flag
            result = run("layout", spec)
            self.assertEqual(result["state"], "unknown")
            self.assertIn("actuation", result["placement"]["missing"]["A"])
            self.assertEqual(result["placement"]["holes"], original["placement"]["holes"])
            self.assertGreater(result["placement"]["holes"], 0)

    def test_registered_turn_and_back_face(self):
        spec = example("mirror")
        r = run("layout", spec)
        self.assertEqual(r["state"], "pass")
        self.assertEqual([leg["length_mm"] for leg in r["routes"]], [100, 150])
        self.assertEqual(r["placement"]["holes"], 4)
        station = r["placement"]["stations"]["M"]
        self.assertEqual(station["actuation"], "manual")
        self.assertEqual(station["bounds_mm"], [[60.6, 117.9], [82.1, 139.6]])
        self.assertEqual(r["routes"][0]["incidence_deg"], 45)
        self.assertNotIn("incidence_deg", r["routes"][1])
        # An existing mount remains bound even when the default example changes.
        spec["placement"]["stations"]["M"]["record"] = MIRROR
        other = run("layout", spec)["placement"]["stations"]["M"]
        self.assertEqual(other["actuation"], "motorized")
        self.assertEqual(other["holes_mm"], station["holes_mm"])
        self.assertEqual(other["bounds_mm"], [[54.9, 130.1], [69.9, 145.1]])
        spec["nodes"][0]["center_mm"] = [0, 100]
        spec["nodes"][2]["center_mm"] = [100, 200]
        for edge in spec["edges"]:
            del edge["angle_deg"]
        bad = run("layout", spec)
        self.assertEqual(bad["state"], "fail")
        self.assertIn("back", str(bad["issues"]))

    def test_registered_diagonal_is_separate_from_outer_reference(self):
        spec = example("mirror")
        spec["nodes"][1]["kind"] = "pbs"
        spec["placement"]["stations"]["M"]["record"] = "mt-cube-pbs-1inch-vertical-r1"
        self.assertEqual(run("layout", spec)["state"], "pass")
        spec["nodes"][2]["center_mm"] = [0, 100]
        spec["edges"][1]["angle_deg"] = 180
        self.assertIn("splitter", str(run("layout", spec)["issues"]))

    def test_same_mirror_each_arrival_needs_its_own_catalog_check(self):
        spec = example("mirror")
        spec["nodes"] += [
            dict(id="I2", kind="port", center_mm=[99, 5]),
            dict(id="O2", kind="port", center_mm=[195, 101]),
        ]
        spec["edges"] += [
            {"from": "I2", "to": "M", "radius_mm": 2},
            {"from": "M", "to": "O2", "radius_mm": 2},
        ]
        layout = run("layout", spec)
        self.assertEqual(layout["state"], "pass")
        self.assertEqual(layout["placement"]["holes"], 4)
        angles = [r["incidence_deg"] for r in layout["routes"] if r["to"] == "M"]
        self.assertEqual(len(angles), 2)
        self.assertEqual(angles[0], 45)
        self.assertAlmostEqual(angles[1], 45.60309119)
        parts = [
            run(
                "select",
                dict(
                    kind="mirror",
                    wavelength_nm=1064,
                    aperture=dict(radius_mm=1, incidence_deg=angle),
                ),
            )
            for angle in angles
        ]
        self.assertTrue(parts[0]["candidates"])
        self.assertFalse(parts[1]["candidates"])
        self.assertTrue(parts[1]["rejected"])
        self.assertEqual(
            {r["aperture"]["reason"] for r in parts[1]["rejected"]},
            {"Incidence outside catalog range"},
        )

    def test_all_holes_and_grid_phase(self):
        spec = one(MIRROR, anchor_mm=[100, 100])
        spec["placement"]["board"] = {"pitch_mm": 25, "origin_mm": [12.5, 12.5]}
        self.assertEqual(run("layout", spec)["state"], "pass")
        spec["placement"]["stations"]["A"]["anchor_mm"] = [112.5, 112.5]
        self.assertEqual(run("layout", spec)["state"], "fail")
        spec["placement"]["stations"]["A"].update(anchor_mm=[100, 100], yaw_deg=45)
        self.assertIn("misses", str(run("layout", spec)["issues"]))

    def test_step_is_not_a_hole_check_and_search_resumes(self):
        spec = one(MIRROR)
        spec["step_mm"] = 12.5
        spec["nodes"][0]["positions_mm"] = [[139, 100]]
        self.assertEqual(run("layout", spec)["state"], "fail")
        spec["nodes"][0]["positions_mm"].append([150, 100])
        self.assertEqual(run("layout", spec)["placement"]["stations"]["A"]["anchor_mm"], [150, 100])

    def test_offset_and_pitch_in_both_search_directions(self):
        for reverse in (True, False):
            spec = one("waveplate-single-05-m1", "hwp")
            spec["nodes"].append(dict(id="P", kind="port", center_mm=[0, 100]))
            src, dst, angle = ("A", "P", 180) if reverse else ("P", "A", 0)
            spec["edges"] = [
                {"from": src, "to": dst, "min_mm": 101, "max_mm": 108, "angle_deg": angle}
            ]
            r = run("layout", spec)
            self.assertEqual(r["state"], "pass")
            a = r["placement"]["stations"]["A"]
            self.assertAlmostEqual(a["anchor_mm"][0], 100)
            self.assertAlmostEqual(a["center_mm"][0], 105.36)
            spec["nodes"][0]["center_mm"] = [100, 100]
            self.assertEqual(run("layout", spec)["state"], "fail")

    def test_reserved_and_shared_holes_are_checked_per_board(self):
        spec = one(MIRROR, anchor_mm=[100, 100])
        spec["placement"]["occupied_holes_mm"] = [[112.5, 112.5]]
        self.assertIn("Shared", str(run("layout", spec)["issues"]))
        spec["placement"]["occupied_holes_mm"] = []
        self.assertEqual(run("layout", spec)["state"], "pass")
        spec["nodes"].append(dict(id="B", kind="mirror"))
        spec["placement"]["stations"]["B"] = dict(record=MIRROR, anchor_mm=[125, 100])
        self.assertIn("Shared", str(run("layout", spec)["issues"]))

    def test_missing_record_and_known_height_mismatch_are_distinct(self):
        spec = one("unregistered")
        spec["nodes"][0].update(center_mm=[100, 100], size_mm=[40, 40])
        for ref in ("unregistered", "uvfc46-uma1-r1"):
            spec["placement"]["stations"]["A"]["record"] = ref
            r = run("layout", spec)
            self.assertEqual(r["state"], "unknown")
            self.assertIn("A", r["placement"]["missing"])
            self.assertFalse(r["manufacturing_released"])
        spec["placement"]["stations"]["A"]["record"] = MIRROR
        spec["placement"]["height_mm"] = 75
        self.assertEqual(run("layout", spec)["state"], "fail")
        spec["placement"]["height_mm"] = 62.5
        spec["nodes"][0]["kind"] = "lens"
        self.assertIn("Wrong kit type", str(run("layout", spec)["issues"]))

    def test_asymmetric_box_blocks_a_third_beam_even_if_user_box_is_tiny(self):
        spec = one(MIRROR, anchor_mm=[100, 100])
        spec["nodes"][0]["size_mm"] = [1, 1]
        spec["nodes"] += [
            dict(id=k, kind="port", center_mm=[x, 140]) for k, x in [("I", 0), ("O", 300)]
        ]
        spec["edges"] = [{"from": "I", "to": "O", "radius_mm": 1}]
        self.assertIn("obstruction", str(run("layout", spec)["issues"]))
        for row in spec["nodes"][1:]:
            row["center_mm"][1] = 65
        self.assertEqual(run("layout", spec)["state"], "pass")
        for row in spec["nodes"][1:]:
            row["center_mm"][1] = 0.5
        self.assertIn("beam outside", str(run("layout", spec)["issues"]))

    def test_through_and_dichroic_directions(self):
        spec = example("mirror")
        spec["nodes"][1]["kind"] = "lens"
        m = spec["placement"]["stations"]["M"]
        m["record"] = "new-lens-filter"
        del spec["edges"][1]["angle_deg"]
        self.assertIn("Grazing", str(run("layout", spec)["issues"]))
        spec["nodes"][2]["center_mm"] = [100, 200]
        self.assertEqual(run("layout", spec)["state"], "fail")
        m["yaw_deg"] = 90
        self.assertEqual(run("layout", spec)["state"], "pass")
        spec["nodes"][1]["kind"] = "dichroic"
        m.update(record="fixed-dichroic-1inch-45-r1", yaw_deg=0)
        self.assertEqual(run("layout", spec)["state"], "pass")
        spec["nodes"][2]["center_mm"] = [0, 100]
        self.assertEqual(run("layout", spec)["state"], "fail")
        spec["nodes"][2]["center_mm"] = [250, 100]
        self.assertEqual(run("layout", spec)["state"], "pass")

    def test_off_center_hit_stays_on_one_face_and_inside_the_optic(self):
        spec = example("mirror")
        m = spec["nodes"][1]
        m["ports"] = {"hit": {"offset_mm": [17, 0]}}
        spec["nodes"][0]["center_mm"] = [117, 0]
        spec["edges"][0]["to"] = "M.hit"
        self.assertIn("off optical plane", str(run("layout", spec)["issues"]))
        # Point (102,102) is on the 45 degree mirror. An output from (100,100) is not its continuation.
        spec["nodes"][0]["center_mm"] = [102, 0]
        m["ports"]["hit"]["offset_mm"] = [2, 2]
        self.assertIn("discontinuous", str(run("layout", spec)["issues"]))
        spec["nodes"][2]["center_mm"] = [250, 102]
        spec["edges"][1]["from"] = "M.hit"
        self.assertEqual(run("layout", spec)["state"], "pass")
        spec["edges"][1]["radius_mm"] = 8
        self.assertIn("outside optic", str(run("layout", spec)["issues"]))

    def test_mounted_bundle_and_replay(self):
        spec = example("mirror")
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "example"
            delivery.issue(target, "layout", spec, run("layout", spec))
            self.assertTrue(delivery.verify(target, run)["verified"])
            drawing = target / "board.svg"
            self.assertIn(
                spec["placement"]["stations"]["M"]["record"], drawing.read_text(encoding="utf-8")
            )
            ElementTree.parse(drawing)
            drawing.write_text("<svg/>", encoding="utf-8")
            with self.assertRaises(ValueError):
                delivery.verify(target, run)

    def test_old_geometry_bundle_and_scope(self):
        spec = dict(
            nodes=[dict(id="S", kind="source", size_mm=[5, 5], center_mm=[15, 15])],
            board_mm=[50, 50],
            edges=[],
        )
        r = run("layout", spec)
        files = delivery.render("layout", spec, r)
        self.assertIn(b"mounting unverified", files.pop("board.svg"))
        del files["manifest.json"]
        files["manifest.json"] = delivery._manifest("layout", files)
        with TemporaryDirectory() as tmp:
            for name, data in files.items():
                (Path(tmp) / name).write_bytes(data)
            self.assertTrue(delivery.verify(tmp, run)["verified"])

    def test_standard_fanout_in_every_board_direction(self):
        for direction in ("+x", "-x", "+y", "-y"):
            spec = example("fiber")
            spec["requirements"].update(direction=direction, board_mm=[900, 900])
            r = run("propose", spec)
            self.assertEqual(
                (r["nominal"], r["placement"], r["state"]), ("pass", "pass", "unknown")
            )
            self.assertEqual((r["power_rank"], r["coupling"]["spatial"]["rank"]), (3, 12))
            view = plain(core.loads(core.dumps(r["design"]["views"]["layout"]["payload"])))
            self.assertEqual(view["placement"]["holes"], 96)
            self.assertEqual([e["length_mm"] for e in view["routes"] if e["from"] == "M1a"], [87.5])
            self.assertEqual(view["spacing_mm"], 100)
            self.assertIn("F1", r["unresolved"])
            self.assertIn(
                b"fiber-coupling-mft-rear-r3", delivery.render("propose", spec, r)["bom.csv"]
            )

    def test_small_board_proposal_is_only_an_envelope_study(self):
        spec = example("fiber")
        spec["requirements"]["board_mm"] = [450, 350]
        r = run("propose", spec)
        self.assertEqual(r["placement"], "unknown")
        view = plain(core.loads(core.dumps(r["design"]["views"]["layout"]["payload"])))
        self.assertTrue(all(v % 12.5 == 0 for p in view["parts"] for v in p["center_mm"]))
        self.assertFalse(r["manufacturing_released"])
