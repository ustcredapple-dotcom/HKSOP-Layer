"""Review-only presets, exercised without the optional assembly library or CAD."""

import math
import unittest
from fractions import Fraction as Q

from hksop.tools import decode, encode, run

D, C, L50 = "AI21-D-R1", "AI21-C-R1", "L50-UP-C-R1"
SHORT, TALL = "H12.5-B4-R3", "H25-B6-R2"
# Each row in the R1 clocking table corresponds to the next 45° yaw datum.
# Keep the reviewed hole identities independent of the clocking algorithm.
CLOCKING = (
    ("M4-1", 0, 0),
    ("M4-2", 270, 135),
    ("M4-3", 90, 0),
    ("M4-4", 0, 135),
    ("M4-5", 180, 0),
    ("M4-6", 90, 135),
    ("M4-7", 270, 0),
    ("M4-8", 180, 135),
)


class AdjustmentMap(unittest.TestCase):
    def settings(self, sku, value, expected="candidate", **requirements):
        requirements.setdefault("axis", "pitch" if sku == L50 else "yaw")
        request = dict(sku=sku, requirements=dict(requirements, value=value))
        result = decode(encode(run("adjustment_map", request)))
        self.assertEqual(result["state"], "blocked")
        self.assertIs(result["manufacturing_released"], False)
        self.assertEqual(result["geometry_state"], expected, result)
        if expected == "candidate":
            self.assertTrue(result["settings"])
        if expected == "incompatible":
            self.assertFalse(result["settings"])
        return result["settings"]

    def test_inspect_blocked_presets_offline(self):
        request = dict(kind="adjustment", wavelength_nm=None)
        rows = run("select", request)["candidates"]
        self.assertEqual(
            {r["sku"]: (r["axis"], r["mount"]) for r in rows},
            {D: ("yaw", "board"), C: ("yaw", "post"), L50: ("pitch", "side")},
        )
        for row in rows:
            self.assertEqual(row["status"], "blocked")
            self.assertIs(row["manufacturing_released"], False)
        for filters, expected in (
            ({"axis": "pitch"}, "pass"),
            ({"axis": "yaw"}, "fail"),
            ({"proof_load_n": 1}, "unknown"),
        ):
            test = run("check_part", dict(request, sku=L50, filters=filters))
            self.assertEqual(test["state"], expected)
            self.assertIs(test["manufacturing_released"], False)
            selected = run("select", dict(request, filters=filters))
            self.assertEqual(L50 in {r["sku"] for r in selected["candidates"]}, expected == "pass")

    def test_distinct_assembly_references_and_top_access_plate(self):
        rows = run("select", dict(kind="adjustment", wavelength_nm=None))["candidates"]
        parts = {r["sku"]: r for r in rows}
        direct, post, side = parts[D], parts[C], parts[L50]
        for key in ("step_sha256", "mesh_sha256"):
            self.assertEqual(len({r[key] for r in rows}), 3)
            for row in rows:
                self.assertRegex(row[key], r"^[0-9a-f]{64}$")
        self.assertEqual(direct["board_screws"], 4)
        self.assertEqual(direct["board_thread"], "M6")
        self.assertEqual((direct["lock_holes"], direct["active_locks"]), (8, 1))
        self.assertEqual(direct["bases"]["M6-grid-25"]["adapter_face_mm"], 12.5)
        self.assertEqual(post["bases"][SHORT]["adapter_face_mm"], 25)
        self.assertEqual(post["bases"][TALL]["adapter_face_mm"], 37.5)
        self.assertEqual(post["bases"][TALL]["evidence"], "interface_only")
        self.assertEqual(post["lower_plate"], side["lower_plate"])
        self.assertNotEqual(post["upper_plate"]["step_sha256"], side["upper_plate"]["step_sha256"])
        self.assertEqual(side["upper_plate"]["id"], "C-U-L50")
        self.assertEqual(side["pivot_cad_mm"], [-50, 0, 62.5])

    def test_all_vertical_datums_and_holes(self):
        for k, (hole, clock, pair) in enumerate(CLOCKING):
            angle = k * 45
            with self.subTest(coarse=angle):
                (direct,) = self.settings(D, angle, base="M6-grid-25")
                (post,) = self.settings(C, angle, base=SHORT)
                self.assertEqual(direct["lock_hole"], hole)
                self.assertEqual((post["post_clock_deg"], post["post_pair_deg"]), (clock, pair))
                self.assertEqual(post["side_port_deg"], -35)
                for row, height in ((direct, 50), (post, 62.5)):
                    self.assertEqual(row["slot_azimuth_deg"], (angle + 90) % 360)
                    self.assertEqual((row["coarse_deg"], row["fine_deg"]), (angle, 0))
                    self.assertEqual(row["mirror_height_mm"], height)
                    x, y, z = row["normal"]
                    self.assertAlmostEqual(x, -math.sin(math.radians(angle)))
                    self.assertAlmostEqual(y, math.cos(math.radians(angle)))
                    self.assertAlmostEqual(z, 0)

    def test_shared_endpoints_include_both_settings_even_at_wrap(self):
        for sku, options in ((D, {}), (C, {"base": SHORT})):
            for start in range(0, 360, 45):
                with self.subTest(sku=sku, start=start):
                    rows = self.settings(sku, start + 22.5, **options)
                    self.assertCountEqual(
                        [(r["coarse_deg"], r["fine_deg"]) for r in rows],
                        [(start, 22.5), ((start + 45) % 360, -22.5)],
                    )

    def test_negative_angles_and_continuous_fine_motion(self):
        for value in (Q(-1, 3), Q(1079, 3)):
            (row,) = self.settings(D, value)
            self.assertEqual((row["coarse_deg"], row["fine_deg"]), (0, Q(-1, 3)))
        self.assertCountEqual(
            [(r["coarse_deg"], r["fine_deg"]) for r in self.settings(D, -22.5)],
            [(315, 22.5), (0, -22.5)],
        )

    def test_only_the_direct_side_port_farther_from_the_m6_heads_is_active(self):
        # The two ports are equally far from the corner heads at the zero datum.
        for angle, expected in ((0, 22.5), (22.5, 157.5), (-22.5, 22.5), (382.5, 157.5)):
            with self.subTest(angle=angle):
                rows = self.settings(D, angle)
                self.assertEqual({r["side_port_deg"] for r in rows}, {expected})

    def test_pose_identity_needs_matching_datum_and_base_as_well_as_angle(self):
        # Both assemblies show +22.5° but have different coarse settings.
        for sku, matching in ((D, 0), (C, 45)):
            options = {} if sku == D else {"adapter_face_mm": 25}
            rows = self.settings(sku, 22.5, **options)
            self.assertEqual(len(rows), 2)
            for row in rows:
                self.assertIs(row["step_pose_matches"], row["coarse_deg"] == matching)
        (post,) = self.settings(C, 22.5, post_clock_deg=270, adapter_face_mm=37.5)
        self.assertEqual((post["base"], post["mirror_height_mm"]), (TALL, 75))
        self.assertEqual(post["evidence"], "interface_only")
        self.assertFalse(post["step_pose_matches"])
        self.settings(C, 0, "incompatible", adapter_face_mm=25, height_mm=75)
        self.settings(D, 0, "incompatible", adapter_face_mm=50)

    def test_slot_end_allowance_is_not_working_travel(self):
        for value in (Q("22.50001"), 25):
            (row,) = self.settings(D, value)
            self.assertEqual((row["coarse_deg"], row["fine_deg"]), (45, value - 45))
            self.settings(C, value, "incompatible", post_clock_deg=0)

    def test_only_two_datums_for_each_fixed_column(self):
        for clock in (0, 90, 180, 270):
            for _, foot, pair in CLOCKING:
                with self.subTest(clock=clock, foot=foot, pair=pair):
                    expected = "candidate" if clock == foot else "incompatible"
                    rows = self.settings(
                        C, (foot + pair) % 360, expected, post_clock_deg=clock, base=TALL
                    )
                    if rows:
                        self.assertEqual([r["post_pair_deg"] for r in rows], [pair])

    def test_mirror_height_is_distinct_from_the_adapter_face(self):
        self.assertCountEqual([r["mirror_height_mm"] for r in self.settings(C, 0)], [62.5, 75])
        for post, height in ((SHORT, 62.5), (TALL, 75)):
            (row,) = self.settings(C, 0, height_mm=height)
            self.assertEqual(row["mirror_height_mm"], height)
            self.settings(C, 0, "incompatible", base=post, height_mm=height - 37.5)
        self.settings(D, 0, "incompatible", height_mm=12.5)

    def test_single_horizontal_pitch_datum_rotates_about_positive_x(self):
        for angle in (-22.5, 0, 22.5):
            (row,) = self.settings(L50, angle)
            self.assertEqual((row["coarse_deg"], row["fine_deg"]), (0, angle))
            self.assertEqual(row["mirror_height_mm"], 62.5)
            self.assertIs(row["step_pose_matches"], angle == 22.5)
            x, y, z = row["normal"]
            self.assertAlmostEqual(x, 0)
            self.assertAlmostEqual(y, math.cos(math.radians(angle)))
            self.assertAlmostEqual(z, math.sin(math.radians(angle)))
        for angle in (-25, 22.50001, 45, 360):
            self.settings(L50, angle, "incompatible")
        self.settings(L50, 0, "incompatible", axis="yaw")
        self.settings(D, 0, "incompatible", axis="pitch")

    def test_no_live_adjustment_or_accuracy_from_scale_divisions(self):
        for sku in (D, C, L50):
            self.settings(sku, 0, "incompatible", live=True)
            self.settings(sku, 0, "unknown", accuracy=1)

    def test_mechanical_catalog_rejects_optical_settings(self):
        base = dict(kind="adjustment", wavelength_nm=None)
        for request in (dict(base, wavelength_nm=532), dict(base, aperture={"radius_mm": 2})):
            with self.subTest(request=request), self.assertRaises(ValueError):
                run("select", request)
            with self.subTest(request=request), self.assertRaises(ValueError):
                run("check_part", dict(request, sku=D))

    def test_reject_malformed_requirements(self):
        req = dict(axis="yaw", value=0)
        for fields in (
            {},
            {"axis": "yaw"},
            {"value": 10},
            dict(req, axis="roll"),
            dict(req, value=True),
            dict(req, post_clock_deg=False),
            dict(req, post_clock_deg=45),
            dict(req, live=1),
            dict(req, height_mm=True),
            dict(req, accuracy=-1),
            dict(req, step_deg=5),
            dict(req, adapter_face_mm=False),
            dict(req, adapter_face_mm=-1),
            dict(req, wavelength_nm=532),
            dict(req, aperture={"radius_mm": 2}),
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                run("adjustment_map", dict(sku=C, requirements=fields))
