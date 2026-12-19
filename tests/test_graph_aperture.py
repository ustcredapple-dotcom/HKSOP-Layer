"""Exercise projected clear apertures through the public graph and catalog actions."""

import math
import unittest
from fractions import Fraction as Q

from hksop.tools import run


def path(beam, *visits):
    """One optical path. Visits sharing a physical station keep distinct input ports."""
    vectors = {"I": {"v": beam}}
    maps = {}
    src = "I"
    for i, (name, op, station, params) in enumerate(visits):
        dst = "O" if i == len(visits) - 1 else "After" + name
        vectors[dst] = {}
        node = {
            "op": "bench_" + op,
            "in": [src],
            "out": [dst],
            "params": {"fields": list(beam), **params},
        }
        if station:
            node["hardware"] = station
        maps[name] = node
        src = dst
    maps["Path"] = {"op": "group", "in": ["I"], "out": ["O"], "children": list(maps)}
    return {
        "format": "HKSOP/0.7",
        "mode": "candidate",
        "id": "Sizing",
        "root": "Path",
        "vectors": vectors,
        "maps": maps,
    }


def mirror(name, station=None, **aperture):
    return name, "mirror", station, {"aperture": aperture} if aperture else {}


def select(**aperture):
    return run("select", {"kind": "mirror", "wavelength_nm": 399, "aperture": aperture})


class CatalogSizing(unittest.TestCase):
    def test_choose_smallest_eligible_mirror_by_incident_beam_diameter(self):
        # Beam diameters are twice the API's 1/e² radius. The 25.4 mm mirror
        # has 22.86 mm clear glass before the cos(theta) projection.
        for diameter, angle, expected in (
            (20, 45, "BDM2-UVA"),
            (20, 0, "BDM2-UVA"),
            (10, 45, "BDM1-UVA"),
        ):
            with self.subTest(diameter=diameter, angle=angle):
                result = select(radius_mm=Q(diameter, 2), incidence_deg=angle)
                self.assertEqual(result["selected"], expected)
                first = result["candidates"][0]
                self.assertEqual(first["sku"], expected)
                check = first["aperture"]
                self.assertEqual(check["state"], "pass")
                self.assertAlmostEqual(
                    check["projected_clear_mm"],
                    float(first["clear_mm"]) * math.cos(math.radians(angle)),
                )
                self.assertGreater(check["margin_mm"], 0)
                self.assertFalse(result["manufacturing_released"])

    def test_catalog_q_uses_supplied_wavelength_and_rejects_ambiguous_radius(self):
        result = select(qRe=0, qIm=100, incidence_deg=0)
        radius = result["candidates"][0]["aperture"]["radius_mm"]
        self.assertAlmostEqual(radius, math.sqrt(399e-6 * 100 / math.pi))
        with self.assertRaises(ValueError):
            select(qRe=0, qIm=100, radius_mm=1, incidence_deg=0)

    def test_strict_equality_and_tighter_loss_budget(self):
        for rule in (
            dict(radius_mm=Q(762, 100), incidence_deg=0),  # 3w = 22.86 mm
            dict(radius_mm=5, incidence_deg=45, max_loss=Q(1, 1000)),
            dict(radius_mm=5, incidence_deg=45, offset_mm=1),
        ):
            with self.subTest(rule=rule):
                result = select(**rule)
                self.assertEqual(result["selected"], "BDM2-UVA")
                rejected = {r["sku"]: r["aperture"] for r in result["rejected"]}
                self.assertEqual(rejected["BDM1-UVA"]["state"], "fail")

    def test_missing_radius_and_excessive_incidence_do_not_select(self):
        unresolved = select(incidence_deg=0)
        self.assertEqual(unresolved["matched"], 0)
        self.assertTrue(unresolved["pending"])
        self.assertIsNone(select(radius_mm=1, incidence_deg=46)["selected"])


class GraphSizing(unittest.TestCase):
    def test_each_visit_uses_incident_q_after_space_and_lens(self):
        doc = path(
            {"lambda": 780, "qRe": 0, "qIm": 100},
            (
                "L",
                "lens",
                None,
                {
                    "focal": 100,
                    "aperture": {"incidence_deg": 0, "clear_mm": 0.5},
                },
            ),
            ("D", "space", None, {"length": 50}),
            mirror("M", clear_mm=0.4, incidence_deg=0, radius_mm=0.01),
        )
        result = run("trace", {"document": doc})
        visits = result["apertures"]
        self.assertEqual(set(visits), {"L", "M"})
        self.assertEqual((visits["L"]["port"], visits["M"]["port"]), ("I", "AfterD"))
        for port, q in (("AfterL", (-50, 50)), ("AfterD", (0, 50))):
            state = result["vectors"][port]
            self.assertEqual((state["qRe"], state["qIm"]), q)
        for key, scale in (("L", 100), ("M", 50)):
            self.assertEqual(visits[key]["state"], "pass")
            self.assertAlmostEqual(visits[key]["radius_mm"], math.sqrt(780e-6 * scale / math.pi))
        # Declaring a larger local footprint is conservative. A smaller one
        # above did not erase the propagated q evidence.
        doc["maps"]["M"]["params"]["aperture"]["radius_mm"] = 0.15
        enlarged = run("trace", {"document": doc})
        self.assertEqual(enlarged["apertures"]["M"]["state"], "fail")
        self.assertFalse(enlarged["inside_domain_and_windows"])

    def test_position_error_and_additional_offset_both_consume_radial_clearance(self):
        doc = path(
            {"lambda": 399, "dx": 300, "da": 0, "dh": -400, "db": 0},
            mirror("M", clear_mm=5, incidence_deg=0, radius_mm=1, offset_mm=0.5),
        )
        result = run("trace", {"document": doc})
        decision = result["apertures"]["M"]
        self.assertAlmostEqual(decision["offset_mm"], 1)
        self.assertAlmostEqual(decision["margin_mm"], 0)
        self.assertEqual(decision["state"], "fail")
        self.assertFalse(result["inside_domain_and_windows"])

    def test_missing_angle_or_beam_cannot_approve_an_optic(self):
        for rule in (dict(radius_mm=1), dict(incidence_deg=0), {}):
            with self.subTest(rule=rule):
                doc = path({"lambda": 399}, mirror("M", **rule))
                self.assertEqual(
                    run("trace", {"document": doc})["apertures"]["M"]["state"], "unknown"
                )
                sized = run("size_optics", {"document": doc})
                self.assertNotEqual(sized["state"], "candidate")
                self.assertIsNone(sized["selected"]["M"])

    def test_shared_hardware_must_satisfy_both_visits_before_preferences(self):
        doc = path(
            {"lambda": 399},
            mirror("First", "Shared", radius_mm=5, incidence_deg=0),
            mirror("Second", "Shared", radius_mm=10, incidence_deg=45),
        )
        result = run("size_optics", {"document": doc, "sku_order": ["BDM05-UVA", "BDM1-UVA"]})
        self.assertEqual(result["state"], "candidate")
        self.assertEqual(result["selected"], {"Shared": "BDM2-UVA"})
        self.assertFalse(result["manufacturing_released"])
        for key, state in (("First", "pass"), ("Second", "fail")):
            self.assertEqual(result["visits"][key]["checks"]["BDM1-UVA"]["state"], state)

    def test_disjoint_per_visit_filters_leave_no_common_hardware(self):
        doc = path(
            {"lambda": 399},
            mirror("First", "Shared", radius_mm=1, incidence_deg=0),
            mirror("Second", "Shared", radius_mm=1, incidence_deg=0),
        )
        filters = {"First": {"diameter_mm": 25.4}, "Second": {"diameter_mm": 50.8}}
        result = run("size_optics", {"document": doc, "filters": filters})
        self.assertEqual(result["state"], "unknown")
        self.assertIsNone(result["selected"]["Shared"])

    def test_user_stop_cannot_supply_missing_catalog_lens_clearance(self):
        for w, clear in ((1, 10), (10, 50)):
            with self.subTest(radius=w, clear=clear):
                rule = dict(radius_mm=w, incidence_deg=0, clear_mm=clear)
                doc = path(
                    {"lambda": 399, "dx": 0, "da": 0},
                    ("L", "lens", None, {"focal": 100, "aperture": rule}),
                )
                result = run("size_optics", {"document": doc})
                self.assertNotEqual(result["state"], "candidate")
                self.assertIsNone(result["selected"]["L"])

    def test_fixed_catalog_mirror_cannot_grow_from_a_larger_declared_stop(self):
        doc = path(
            {"lambda": 399},
            mirror("M", "BDM1-UVA/M1", radius_mm=10, clear_mm=50, incidence_deg=45),
        )
        trace = run("trace", {"document": doc})
        self.assertEqual(trace["apertures"]["M"]["state"], "fail")
        self.assertFalse(trace["inside_domain_and_windows"])
        self.assertIsNone(run("size_optics", {"document": doc})["selected"]["BDM1-UVA/M1"])

    def test_aom_matching_rejects_incompatible_nominal_rf_even_if_aperture_fits(self):
        for rf, sku in ((80, None), (100, "AOM10-399-100")):
            with self.subTest(rf=rf):
                params = dict(
                    rf=rf, order=1, eta=0.5, aperture=dict(radius_mm=0.1, incidence_deg=0)
                )
                doc = path(
                    {"lambda": 399, "power": 10, "freqShift": 0},
                    ("A", "aom", None, params),
                )
                sized = run("size_optics", {"document": doc})
                self.assertEqual(sized["selected"]["A"], sku)

    def test_installed_lens_accepts_measured_clearance_only_within_body(self):
        station = "CX10613/L"
        for clear, expected in ((20, "CX10613"), (50, None)):
            with self.subTest(clear=clear):
                doc = path(
                    {"lambda": 399, "dx": 0, "da": 0},
                    (
                        "L",
                        "lens",
                        station,
                        {
                            "focal": 100,
                            "aperture": {"clear_mm": clear, "radius_mm": 1, "incidence_deg": 0},
                        },
                    ),
                )
                result = run("trace", {"document": doc})
                self.assertEqual(result["apertures"]["L"]["state"] == "pass", expected is not None)
                self.assertEqual(
                    run("size_optics", {"document": doc})["selected"][station], expected
                )

    def test_rf_sweep_requires_evidence_across_the_interval(self):
        doc = run("example", {"name": "double_pass"})["request"]["document"]
        doc["vectors"]["I"]["v"]["lambda"] = 399
        doc["factors"]["F"].update(value=100, range=[95, 105])
        for visit in ("A1Forward", "A1Return"):
            params = doc["maps"][visit]["params"]
            params["calibration"].update(wavelength_nm=399, rf_mhz=[95, 105], reference_mhz=100)
            params["aperture"] = dict(radius_mm=0.1, incidence_deg=0)
        result = run("size_optics", {"document": doc})
        self.assertIsNone(result["selected"]["A1"])

    def test_q_without_wavelength_cannot_fall_back_to_smaller_declared_spot(self):
        doc = path(
            {"qRe": 0, "qIm": 100},
            mirror("M", radius_mm=0.01, clear_mm=20, incidence_deg=0),
        )
        traced = run("trace", {"document": doc})
        self.assertEqual(traced["apertures"]["M"]["state"], "unknown")
        self.assertEqual(run("size_optics", {"document": doc})["state"], "unknown")

    def test_fixed_mirror_outside_catalog_incidence_fails_despite_clearance(self):
        doc = path(
            {"lambda": 399},
            mirror("M", "BDM1-UVA/M", radius_mm=1, incidence_deg=55),
        )
        result = run("trace", {"document": doc})
        item = result["apertures"]["M"]
        self.assertGreater(item["margin_mm"], 0)
        self.assertEqual(item["state"], "fail")
        self.assertFalse(result["inside_domain_and_windows"])
        self.assertIsNone(run("size_optics", {"document": doc})["selected"]["BDM1-UVA/M"])

    def test_propagation_alone_can_require_a_larger_shared_mirror(self):
        # No manually assigned radii. Free space increases the return spot
        # from about 5.07 to 10.14 mm on the same physical surface.
        doc = path(
            {"lambda": 399, "qRe": 450, "qIm": 1},
            mirror("First", "Shared", incidence_deg=45),
            ("D", "space", None, {"length": 450}),
            mirror("Second", "Shared", incidence_deg=45),
        )
        result = run("size_optics", {"document": doc, "sku_order": ["BDM1-UVA"]})
        self.assertEqual(result["selected"], {"Shared": "BDM2-UVA"})
        for name, x, status in (("First", 450, "pass"), ("Second", 900, "fail")):
            decision = result["visits"][name]["checks"]["BDM1-UVA"]
            self.assertAlmostEqual(decision["radius_mm"], math.sqrt(399e-6 * (1 + x * x) / math.pi))
            self.assertEqual(decision["state"], status)
