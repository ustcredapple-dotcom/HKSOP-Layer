"""Nominal support interfaces, tested without a CAD installation or private assets."""

import unittest
from fractions import Fraction as Q

from hksop.tools import decode, encode, run


def mapped(sku, **options):
    return decode(encode(run("support_map", dict(sku=sku, **options))))


class Supports(unittest.TestCase):
    def test_selection_checks_and_isolation(self):
        request = dict(kind="support", wavelength_nm=None)
        rows = run("select", request)["candidates"]
        self.assertEqual({r["sku"] for r in rows}, {"VB6-R4", "OBJ-P3-S4"})
        for row in rows:
            self.assertRegex(row["step_sha256"], r"^[0-9a-f]{64}$")
            self.assertFalse(row["manufacturing_released"])
            self.assertEqual(row["status"], "review")
            self.assertEqual(mapped(row["sku"])["record"], row)
        r = dict(request, sku="VB6-R4")
        for filters, expected in [
            ({"revision": "R4", "through_mm": 6.4}, "pass"),
            ({"screw_count": 12}, "fail"),
            ({"proof_load_n": 1}, "unknown"),
            ({"revision": "R3", "proof_load_n": 1}, "fail"),
            ({"datum_mm": [False, 0, 0]}, "fail"),
        ]:
            with self.subTest(filters=filters):
                report = run("check_part", dict(r, filters=filters))
                self.assertEqual(report["state"], expected)
                self.assertFalse(report["manufacturing_released"])
                result = run("select", dict(request, filters=filters))
                self.assertEqual(result["matched"], int(expected == "pass"))
        rows[0]["faces"].clear()
        self.assertTrue(run("select", request)["candidates"][0]["faces"])

    def test_bracket_both_mounting_planes(self):
        result = mapped("VB6-R4", values={"offset_mm": [25, 12.5, 0]})
        self.assertFalse(result["manufacturing_released"])
        self.assertNotIn("trace", result)
        row, placed = result["record"], result["placement"]
        self.assertEqual(row["datum_mm"], [0, 0, 0])
        self.assertEqual(row["counterbore_mm"], Q("11.25"))
        self.assertEqual(row["counterbore_depth_mm"], 6)
        self.assertEqual(placed["bounds_mm"], [5, 12.5, 0, 45, 75, 62.5])
        base, wall = (placed["faces"][k] for k in ("base", "wall"))
        self.assertEqual(base["direction"], [0, 0, -1])
        self.assertEqual(wall["direction"], [0, -1, 0])
        xs = [12.5, 37.5]
        self.assertEqual(base["selected_mm"], [[x, y, 0] for x in xs for y in [37.5, 62.5]])
        self.assertEqual(base["spare_mm"], [[x, 50, 0] for x in xs])
        self.assertEqual(wall["selected_mm"], [[x, 12.5, z] for x in xs for z in [25, 50]])
        self.assertEqual(wall["spare_mm"], [[x, 12.5, 37.5] for x in xs])
        self.assertEqual(row["screw_count"], len(base["selected_mm"] + wall["selected_mm"]))
        self.assertNotIn("axis", result["layout_node"]["ports"])

    def test_underside_has_one_pattern_and_three_optical_references(self):
        result = mapped("OBJ-P3-S4")
        row, placed = result["record"], result["placement"]
        self.assertFalse(row["closed_solid_assembly"])
        self.assertEqual(row["kit_skus"], ["WPC2-S4", "OBJ-P3"])
        self.assertEqual(placed["datum_mm"], [-87.5, 0, 162.5])
        self.assertEqual(placed["bounds_mm"][5] - placed["datum_mm"][2], 8)
        face = placed["faces"]["underside"]
        self.assertEqual(face["direction"], [0, 0, 1])
        self.assertEqual(face["spare_mm"], [])
        self.assertEqual(
            face["selected_mm"],
            [[x, y, 162.5] for x in [-112.5, -62.5] for y in [-12.5, 12.5]],
        )
        shifted = mapped("OBJ-P3-S4", values={"offset_mm": [100, 25, Q(1, 3)]})["placement"]
        self.assertEqual(shifted["axis"], [0, 0, -1])
        self.assertEqual(
            shifted["faces"]["underside"]["selected_mm"][0],
            [-12.5, 12.5, Q("162.5") + Q(1, 3)],
        )
        expected = dict(upper_waveplate=Q("123.6"), lower_waveplate=Q("101.4"), objective=45)
        for key, height in expected.items():
            point = shifted["optical_datums_mm"][key]
            self.assertEqual(point, [100, 25, height + Q(1, 3)])

    def test_assembly_matches_the_two_kit_frames(self):
        row = mapped("OBJ-P3-S4")["record"]
        plates, objective = [run("kit_map", {"sku": k})["record"] for k in row["kit_skus"]]
        face = row["faces"]["underside"]
        self.assertEqual(face["direction"], plates["into_support"])
        self.assertEqual([h[:2] for h in face["selected_mm"]], plates["holes_mm"])
        self.assertEqual(row["datum_mm"], plates["mount_center_mm"])
        refs = row["optical_datums_mm"]
        self.assertEqual(refs["objective"], objective["datum_mm"])
        self.assertEqual(
            [refs[k][2] for k in ("upper_waveplate", "lower_waveplate")], plates["plate_z_mm"]
        )
        for part in (plates, objective):
            self.assertEqual(row["axis"], part["incident"])
            for i in range(3):
                self.assertLessEqual(row["bounds_mm"][i], part["bounds_mm"][i])
                self.assertGreaterEqual(row["bounds_mm"][i + 3], part["bounds_mm"][i + 3])

    def test_plan_offsets_recover_the_mount_and_axis(self):
        for sku, shift in [("VB6-R4", [25, 12.5, 0]), ("OBJ-P3-S4", [150, 100, 0])]:
            result = mapped(sku, instance="S", values={"offset_mm": shift})
            placed, node = result["placement"], result["layout_node"]
            self.assertEqual(node["id"], "S")
            center = placed["center_mm"]
            targets = {"post": placed["datum_mm"][:2]}
            if sku == "OBJ-P3-S4":
                targets["axis"] = shift[:2]
            for pin, point in targets.items():
                dx, dy = node["ports"][pin]["offset_mm"]
                self.assertEqual([center[0] + dx, center[1] + dy], point)
            nodes = [dict(node, center_mm=center)]
            plan = run("layout", dict(board_mm=[200, 200], nodes=nodes, edges=[]))
            self.assertEqual(plan["state"], "pass")

    def test_invalid_mappings(self):
        for options in [
            dict(instance="bad id"),
            dict(values={"yaw_deg": 90}),
            dict(optics={}),
            dict(values={"offset_mm": [0, 0]}),
            dict(values={"offset_mm": [False, 0, 1]}),
            dict(values={"offset_mm": [0, 0, 0, 1]}),
            dict(values={"offset_mm": "123"}),
        ]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                mapped("VB6-R4", **options)
        for sku in ("VB6-R3", "WPC2-S4", "OBJ-P3"):
            with self.assertRaises(ValueError):
                mapped(sku)
        for values in [dict(wavelength_nm=532), dict(wavelength_nm=None, aperture={})]:
            with self.assertRaises(ValueError):
                run("select", dict(kind="support", **values))
