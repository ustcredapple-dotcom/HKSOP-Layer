"""Round trips for the bundled kit data, without supplier CAD or a mounted library."""

import math
import unittest
from fractions import Fraction as Q

from hksop.library import kits
from hksop.tools import decode, encode, run


def pose(sku, **options):
    return run("kit_map", dict(sku=sku, **options))


class StandardKits(unittest.TestCase):
    def test_every_pose_is_selectable_bindable_and_placeable(self):
        rows = run("select", {"kind": "kit", "wavelength_nm": None})["candidates"]
        self.assertEqual(len(rows), 21)
        self.assertEqual(len({r["step_sha256"] for r in rows}), 21)
        item = next(r for r in run("query", {})["operations"] if r["operation"] == "bench_kit")
        self.assertEqual(set(item["candidates"]["kit"]), {r["sku"] for r in rows})
        for row in rows:
            sku = row["sku"]
            with self.subTest(sku=sku):
                result = decode(encode(pose(sku)))
                self.assertFalse(result["manufacturing_released"])
                trace = result["trace"]
                self.assertTrue(trace["inside_domain_and_windows"])
                self.assertEqual(list(trace["outputs"]), list(row["directions"]))
                req = result["request"]
                self.assertEqual(run("trace", req), trace)
                m = req["document"]["maps"]["K"]
                m.pop("hardware")
                del m["params"]["kit"]
                catalog = run("bind", dict(sku=sku, kind="kit", maps=["K"]))
                self.assertEqual(catalog["format"], "HKSOP-Components/1")
                self.assertEqual(run("trace", dict(req, catalogs=[catalog])), trace)
                catalog["types"][sku]["params"]["step_sha256"] = "0" * 64
                with self.assertRaisesRegex(ValueError, "Stale kit binding"):
                    run("trace", dict(req, catalogs=[catalog]))
                n = result["layout_node"]
                plan = run(
                    "layout",
                    dict(board_mm=[400, 400], nodes=[dict(n, center_mm=[200, 200])], edges=[]),
                )
                self.assertEqual(plan["state"], "pass")
                ax, post = (n["ports"][p]["offset_mm"] for p in ("axis", "post"))
                root = row.get("post_mm", row.get("mount_center_mm", [0, 0]))
                self.assertEqual(
                    [x - y + u for x, y, u in zip(ax, post, root)], row["datum_mm"][:2]
                )
                if row["family"] not in {"XYC1", "FM01", "LL-UMA1", "AC"}:
                    continue
                self.assertEqual(row["datum_mm"][2], Q(125, 2))
                self.assertEqual(
                    {tuple(h) for h in row["holes_mm"]},
                    {(i, j) for i in (-12.5, 12.5) for j in (-12.5, 12.5)},
                )

    def test_exact_filtering_and_unknowns(self):
        r = dict(kind="kit", wavelength_nm=None, filters={"family": "LL-UMA1"})
        self.assertEqual(run("select", r)["matched"], 3)
        r.update(sku="LL-UMA1-N2")
        self.assertEqual(run("check_part", r)["state"], "pass")
        for name, state in (("travel_deg", "unknown"), ("aperture_mm", "fail")):
            self.assertEqual(run("check_part", dict(r, filters={name: 33}))["state"], state)
        for invalid in ("TF-N2", "LL-UMA1-0", "LOUC1-LL"):
            with self.assertRaises(ValueError):
                pose(invalid)
        with self.assertRaises(ValueError):
            run("bind", dict(sku="LL-UMA1-N2", kind="kit", maps=["K"], turns=1))
        a = kits.get("AC-0")
        a["holes_mm"].clear()
        self.assertEqual(len(kits.get("AC-0")["holes_mm"]), 4)

    def test_xy_circular_window_and_shift(self):
        for sku, x, y in (("XYC1-XY50", 15, 20), ("XYC1-XY800", 240, 320)):
            r = dict(values=dict(dx=x, dh=y))
            self.assertTrue(pose(sku, **r)["trace"]["inside_domain_and_windows"])
            shifted = pose(sku, **r, optics=dict(center_um=[-1, 0]))
            self.assertFalse(shifted["trace"]["inside_domain_and_windows"])
            finite = pose(sku, **r, optics=dict(beam_radius_um=1))
            self.assertFalse(finite["trace"]["inside_domain_and_windows"])
            restored = pose(sku, **r, optics=dict(center_um=[x, y], beam_radius_um=1))
            self.assertTrue(restored["trace"]["inside_domain_and_windows"])
            self.assertEqual(restored["trace"]["outputs"]["T"]["dx"], x)

    def test_both_flip_poses_share_the_indexed_plate(self):
        filters = dict(family="FM01", revision="R2", indexed_yaw_deg=45)
        rows = run("select", dict(kind="kit", wavelength_nm=None, filters=filters))["candidates"]
        self.assertEqual({r["sku"]: r["flip_deg"] for r in rows}, {"FM-IN": 0, "FM-OUT": 90})
        self.assertEqual(len({r["plate_sha256"] for r in rows}), 1)
        for r in rows:
            self.assertRegex(r["plate_sha256"], "^[a-f0-9]{64}$")
            self.assertEqual(r["plate_id"], "FM01_Plate")
            self.assertIn(r["plate_id"], r["assembly"])
            self.assertEqual(r["shoulder_mm"], [8, 2, 2])
            self.assertEqual(r["shoulder_face_offset_mm"], Q(127, 20))
            self.assertEqual(r["datum_mm"], [0, 0, Q(125, 2)])
            self.assertFalse(r["manufacturing_released"])
            self.assertEqual(kits.check_part(r["sku"], {"revision": "M1"})["state"], "fail")

    def test_flip_ports_and_sweep(self):
        active, parked = pose("FM-IN"), pose("FM-OUT")
        self.assertEqual(active["record"]["directions"], {"R": [0, 1, 0]})
        self.assertEqual(parked["record"]["directions"], {"T": [-1, 0, 0]})
        self.assertIsNone(parked["record"]["normal"])
        self.assertEqual(active["layout_node"]["size_mm"], parked["layout_node"]["size_mm"])
        self.assertEqual(active["layout_node"]["ports"], parked["layout_node"]["ports"])
        width, depth = active["layout_node"]["size_mm"]
        self.assertAlmostEqual(width, 52.22, places=6)
        self.assertAlmostEqual(depth, 52.85, places=6)
        with self.assertRaises(ValueError):
            pose("FM-IN", optics={"beam_radius_um": 5200})
        self.assertTrue(
            pose("FM-OUT", optics={"beam_radius_um": 5200})["trace"]["inside_domain_and_windows"]
        )

    def test_filter_power_and_incremental_trim(self):
        for sku in ("LL-UMA1-N13", "LL-UMA1-N2", "LL-UMA1-LP"):
            result = pose(
                sku,
                values={"power": 10, "s1": 5, "s2": 0, "s3": 0, "da": 1},
                optics={"eta": 0.8, "reflectance": 0.25, "trim_urad": 3},
            )
            t, r = result["trace"]["outputs"].values()
            self.assertEqual([t["power"], r["power"], t["s1"], r["s1"]], [6, 2, 3, 1])
            self.assertEqual([t["da"], r["da"]], [1, 7])
            row = result["record"]
            self.assertAlmostEqual(math.hypot(*row["datum_mm"][:2]), 0.093483, places=6)
            self.assertAlmostEqual(math.hypot(*row["directions"]["R"]), 1)
            self.assertEqual(row["directions"]["T"], row["incident"])
        for sku, sign in [("AC-N2", 1), ("LL-UMA1-N2", 1), ("AC-N13", -1), ("LL-UMA1-N13", -1)]:
            x, y, _ = kits.get(sku)["directions"]["R"]
            self.assertAlmostEqual(float(y / x), sign / 3)
        x, y, _ = kits.get("LL-UMA1-LP")["directions"]["R"]
        self.assertAlmostEqual(math.degrees(math.atan2(x, -y)), -3.6)

    def test_invalid_models_are_rejected(self):
        for sku, values, optics in [
            ("AC-N2", {"power": 1}, {}),
            ("AC-LP", {}, {"trim_urad": 1}),
            ("FM-OUT", {"power": 1}, {"eta": 0.9}),
            ("FM-IN", {}, {"center_um": [1, 0]}),
            ("LL-UMA1-LP", {"power": 1}, {"reflectance": 1.1}),
            ("LL-UMA1-LP", {}, {"reflectance": 0.3}),
            ("XYC1-XY50", {}, {"beam_radius_um": -1}),
        ]:
            with self.subTest(sku=sku), self.assertRaises(ValueError):
                pose(sku, values=values, optics=optics)
        req = pose("AC-N13")["request"]
        req["document"]["maps"]["K"]["out"].pop()
        with self.assertRaises(ValueError):
            run("trace", req)

    def test_declared_mechanical_factor_is_shared_by_reference(self):
        req = pose("LL-UMA1-N13")["request"]
        doc = req["document"]
        doc["maps"]["K"]["params"]["trim_urad"] = "@yaw"
        doc["factors"] = {"yaw": {"unit": "urad", "role": "control", "value": -2, "range": [-3, 3]}}
        out = run("trace", req)["outputs"]
        self.assertEqual([out["T"]["da"], out["R"]["da"]], [0, -4])
