"""Mounted device semantics and mechanical interfaces, with no CAD dependency."""

import math
import unittest
from fractions import Fraction as Q

from hksop.library import kits
from hksop.tools import run


def trace(sku, values=None, **optics):
    return run("kit_map", dict(sku=sku, values=values or {}, optics=optics))["trace"]


class Devices(unittest.TestCase):
    def test_terminations_and_open_chopper(self):
        for sku in ["CH-CLOSED", "CT20"]:
            self.assertEqual(trace(sku, {"power": 10})["outputs"], {})
            with self.assertRaises(ValueError):
                trace(sku, {"power": 10}, eta=1)
            d = kits.kit_map(dict(sku=sku))["request"]
            d["document"]["maps"]["K"]["out"] = ["T"]
            d["document"]["vectors"]["T"] = {}
            with self.assertRaises(ValueError):
                run("trace", d)
        for sku in ["CH-OPEN", "CH-OUT"]:
            self.assertEqual(trace(sku, {"power": 10})["outputs"]["T"]["power"], 10)
            self.assertEqual(len(kits.get(sku)["holes_mm"]), 8)
        self.assertEqual(kits.get("CH-CLOSED")["preset_deg"], 18)
        self.assertIsNone(kits.get("CH-OUT")["normal"])
        self.assertEqual(kits.get("CT20")["datum_mm"], [Q("-18.3"), 0, Q("62.5")])
        self.assertFalse(trace("CH-OUT", {"dx": 6100})["inside_domain_and_windows"])

    def test_nd_needs_calibrated_transmission_for_power(self):
        args = dict(power=10, s1=1, s2=2, s3=-3)
        with self.assertRaises(ValueError):
            trace("ND", args)
        self.assertEqual(trace("ND", args, eta=0.1)["outputs"]["T"]["s3"], Q(-3, 10))
        self.assertEqual(kits.get("ND")["post_mm"], [25, -25])
        for sku in ["PEM", "ND", "CH-OUT", "DMT", "WPC2-S4"]:
            with self.subTest(sku=sku), self.assertRaises(ValueError):
                trace(sku, focal=100)

    def test_dichroic_plate_orientation_and_power(self):
        r = kits.get("DMT")
        self.assertEqual(r["directions"], {"T": [0, 1, 0], "R": [1, 0, 0]})
        self.assertIn("DMT8 SQ25", r["assembly"])
        outputs = trace("DMT", {"power": 10}, eta=0.9, reflectance=0.25)["outputs"]
        self.assertEqual([outputs[k]["power"] for k in ("T", "R")], [Q(27, 4), Q(9, 4)])
        self.assertTrue(trace("DMT", beam_radius_um=4600)["inside_domain_and_windows"])
        with self.assertRaises(ValueError):
            trace("DMT", beam_radius_um=4800)

    def test_pem_is_an_instantaneous_retarder(self):
        values = dict(power=1, s1=1, s2=0, s3=0)
        with self.assertRaises(ValueError):
            trace("PEM", values, axis=45)
        for phase in (0, 30, 90, 180, -90):
            v = trace("PEM", values, axis=45, retardance_deg=phase)["outputs"]["T"]
            self.assertAlmostEqual(v["s1"], math.cos(math.radians(phase)))
            self.assertEqual(v["s2"], 0)
            self.assertAlmostEqual(v["s3"], -math.sin(math.radians(phase)))
        with self.assertRaises(ValueError):
            trace("PEM", {}, axis=0, retardance_deg=60)

    def test_underside_plate_order_and_objective(self):
        a = dict(power=1, s1=1, s2=0, s3=0)
        with self.assertRaises(ValueError):
            trace("WPC2-S4", a)
        for order, sign in [("QWP_HWP", 1), ("HWP_QWP", -1)]:
            v = trace("WPC2-S4", a, order=order, hwp=0, qwp=45)["outputs"]["T"]
            self.assertEqual(v["s3"], sign)
        self.assertEqual(kits.get("WPC2-S4")["plate_z_mm"], [Q("123.6"), Q("101.4")])
        self.assertEqual(kits.get("OBJ-P3")["hole_plane"], "YZ")
        self.assertEqual(trace("OBJ-P3", {"dx": 10}, focal=5)["outputs"]["T"]["da"], -2000)
        with self.assertRaises(ValueError):
            trace("OBJ-P3", {"qRe": 0, "qIm": 10, "lambda": 532})
        self.assertIsNone(kits.get("OBJ-P3")["aperture_mm"])

    def test_piezo_inverse_for_all_corners(self):
        for z in [-50, 0, 50]:
            for x in [-0.1, 0, 0.1]:
                for y in [-0.1, 0, 0.1]:
                    r = run(
                        "piezo_target", dict(sku="OBJ-P3", values=dict(z_um=z, rx_deg=x, ry_deg=y))
                    )
                    a, b, c = (r["delta_um"][key] for key in "ABC")
                    self.assertEqual((a + b) / 2, z)
                    self.assertAlmostEqual(math.degrees((a - c) / 53000), x)
                    self.assertAlmostEqual(math.degrees((c - b) / 53000), y)
        for sku, shift in [("ND", 0), ("OBJ-P3", 51), ("OBJ-P3", True)]:
            with self.assertRaises(ValueError):
                run("piezo_target", dict(sku=sku, values=dict(z_um=shift, rx_deg=0, ry_deg=0)))
