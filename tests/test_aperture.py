"""Single-surface aperture checks. All lengths except lambda are in mm."""

import json
import math
import unittest
from fractions import Fraction as Q

from hksop.language import core
from hksop.library.aperture import check, factor, radius_mm


class LocalGaussianTests(unittest.TestCase):
    def test_waist_and_either_side_of_the_rayleigh_range(self):
        # 1000 nm = 0.001 mm. For w0 = 1 mm, zR = pi * 1000 mm in air.
        zr = math.pi * 1000
        beam = {"lambda": 1000, "qRe": 0, "qIm": zr}
        self.assertAlmostEqual(radius_mm(beam), 1)
        for z in (-zr, zr):
            self.assertAlmostEqual(radius_mm(dict(beam, qRe=z)), math.sqrt(2))

    def test_local_q_from_the_exact_language_reader(self):
        beam = core.loads('{"qRe":-50.5,"qIm":50.5,"lambda":780.25}')
        self.assertAlmostEqual(radius_mm(beam), math.sqrt(780.25e-6 * 101 / math.pi))

    def test_missing_evidence_is_distinct_from_invalid_physics(self):
        beam = {"lambda": 399, "qRe": 0, "qIm": 30}
        for key in beam:
            partial = beam.copy()
            del partial[key]
            with self.subTest(key=key), self.assertRaises(core.Unknown):
                radius_mm(partial)
        for change in (dict(qIm=0), {"lambda": -1}, dict(qRe=True), dict(qIm=math.inf)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                radius_mm(dict(beam, **change))


class ApertureTests(unittest.TestCase):
    def test_strict_diameter_boundary_and_looser_loss_limit(self):
        for loss in (None, 1, Q(1, 10)):
            with self.subTest(loss=loss):
                self.assertEqual(factor(loss), 1.5)
                edge = check(1, 3, max_loss=loss)
                self.assertEqual(edge["state"], "fail")
                self.assertEqual(edge["margin_mm"], 0)
                self.assertAlmostEqual(edge["loss_upper_bound"], math.exp(-4.5))
                self.assertEqual(check(1, 3.00001, max_loss=loss)["state"], "pass")

    def test_oblique_boundaries_cannot_pass_from_roundoff(self):
        for angle in (0, 30, 45, 60, 75, 87.1, 89, 89.6):
            diameter = 3 / math.cos(math.radians(angle))
            with self.subTest(angle=angle):
                self.assertEqual(check(1, diameter, angle)["state"], "fail")
                self.assertEqual(check(1, diameter * 1.00001, angle)["state"], "pass")
        self.assertEqual(check(1, math.nextafter(3, math.inf))["state"], "fail")

    def test_offset_is_subtracted_after_projection(self):
        result = check(Q(1, 2), 6, 60, Q(1, 4))
        self.assertEqual(result["state"], "pass")
        self.assertAlmostEqual(result["projected_clear_mm"], 3)
        self.assertAlmostEqual(result["effective_radius_mm"], 1.25)
        self.assertAlmostEqual(result["required_clear_mm"], 4)
        self.assertAlmostEqual(result["margin_mm"], 0.5)
        self.assertAlmostEqual(result["loss_upper_bound"], math.exp(-12.5))
        self.assertFalse(result["manufacturing_released"])
        json.dumps(result, allow_nan=False)
        self.assertEqual(check(0.5, 4, 60, 0.25)["state"], "fail")

    def test_loss_budget_is_non_strict_but_can_tighten_geometry(self):
        loss = math.exp(-8)
        self.assertEqual(factor(loss), 2)
        self.assertEqual(check(1, 4, max_loss=loss)["state"], "pass")
        self.assertEqual(check(1, 4, max_loss=math.nextafter(loss, 0))["state"], "fail")
        self.assertEqual(check(1, 3.9, max_loss=loss)["state"], "fail")
        self.assertAlmostEqual(factor(0.001), 1.8584610944249191)
        for budget in (0.01, 0.001, 0.0001, 1e-9):
            self.assertEqual(check(1, 2 * factor(budget), max_loss=budget)["state"], "pass")
        result = check(1, 8, 60, 0.1, 0.001)
        self.assertAlmostEqual(result["required_clear_mm"], 4 * (factor(0.001) + 0.1))

    def test_no_centered_disc_means_no_useful_transmission_bound(self):
        for result in (check(1, 0), check(1, 2, offset_mm=4), check(1, 100, 90)):
            self.assertEqual(result["state"], "fail")
            self.assertEqual(result["effective_radius_mm"], 0)
            self.assertEqual(result["loss_upper_bound"], 1)
            json.dumps(result, allow_nan=False)
        self.assertIsNone(check(1, 100, 90)["required_clear_mm"])

    def test_unresolved_inputs_cannot_certify_a_surface(self):
        for args in ((None, 4), (1, "*"), (1, 4, None), (1, 4, 0, "*"), (1, 4, 0, 0, "*")):
            with self.subTest(args=args):
                result = check(*args)
                self.assertEqual(result["state"], "unknown")
                self.assertIsNone(result["loss_upper_bound"])
                self.assertIsNone(result["margin_mm"])
                json.dumps(result, allow_nan=False)

    def test_extreme_beam_sizes_do_not_overflow_or_understate_loss_as_zero(self):
        result = check(1e-200, 1e200)
        self.assertEqual(result["state"], "pass")
        self.assertGreater(result["loss_upper_bound"], 0)
        json.dumps(result, allow_nan=False)

    def test_malformed_numbers_and_impossible_budgets(self):
        for loss in (0, -1, 1.1, True, "0.1", math.nan, math.inf):
            with self.subTest(loss=loss), self.assertRaises(ValueError):
                factor(loss)
        for args in (
            (0, 4),
            (-1, 4),
            (1, -3),
            (1, 4, -5),
            (1, 4, 91),
            (1, 4, 0, -0.1),
            (True, 5),
            (1, math.inf),
            (1, math.nan),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                check(*args)
