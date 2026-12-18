"""Point checks for the synthetic double-pass AOM and its unfolded lens relay."""

import unittest
from fractions import Fraction as Q
from importlib.resources import files

from hksop.engine.pipeline import compile_case
from hksop.engine.point import evaluate
from hksop.language import core


def ray(state):
    return tuple(state[k] for k in ("dx", "da", "dh", "db"))


class DoublePass(unittest.TestCase):
    def setUp(self):
        example = files("hksop").joinpath("examples", "double_pass.json")
        self.doc = core.loads(example.read_text(encoding="utf-8"))["document"]

    def trace(self, rf=None, drive=None):
        if rf is not None:
            self.doc["factors"]["F"]["value"] = rf
        if drive is not None:
            self.doc["factors"]["P"]["value"] = drive
        result = evaluate(compile_case(self.doc, ["bench@1"]))
        self.assertFalse(result["manufacturing_released"])
        return result["vectors"]

    def test_two_visits_to_the_same_device(self):
        forward, back = (self.doc["maps"][name] for name in ("A1Forward", "A1Return"))
        self.assertEqual(forward["params"], back["params"])
        p = forward["params"]
        self.assertEqual((p["device"], p["rf"], p["drive"]), ("A1", "@F", "@P"))
        self.assertEqual(p["calibration"]["source"], "synthetic")
        # Evaluate the example as shipped, including both nominal setpoints.
        states = self.trace()
        self.assertEqual((states["AfterAOM"]["power"], states["AfterAOM"]["freqShift"]), (40, 80))
        self.assertEqual((states["O"]["power"], states["O"]["freqShift"]), (16, 160))

    def test_shared_rf_sweep_changes_spot_before_return_and_cancels_pointing(self):
        for rf, drive, efficiency in (
            (75, 1, Q(9, 10)),
            (Q(165, 2), Q(1, 4), Q(3, 16)),
            (85, 1, Q(7, 10)),
        ):
            with self.subTest(rf=rf, drive=drive):
                states = self.trace(rf, drive)
                da, db = 150 * (rf - 80), 200 * (rf - 80)
                self.assertEqual(ray(states["AfterAOM"]), (0, da, 0, db))
                self.assertEqual(ray(states["AtMirror"]), (Q(da, 10), 0, Q(db, 10), 0))
                self.assertEqual(ray(states["BeforeAOM"]), (0, -da, 0, -db))
                self.assertEqual(ray(states["O"]), (0, 0, 0, 0))
                self.assertEqual(states["O"]["freqShift"], 2 * rf)
                self.assertEqual(states["AfterAOM"]["power"], 100 * efficiency)
                self.assertEqual(states["O"]["power"], 100 * efficiency**2)

    def test_independent_input_perturbations_are_inverted_in_both_planes(self):
        # Test the four basis rays, including displaced inputs that give
        # nonzero mirror incidence in the unfolded local frame.
        for component in ("dx", "da", "dh", "db"):
            with self.subTest(component=component):
                source = self.doc["vectors"]["I"]["v"]
                source[component] = 1
                states = self.trace(78, Q(1, 2))
                self.assertEqual(ray(states["AfterMirror"]), ray(states["AtMirror"]))
                self.assertEqual(
                    ray(states["BeforeAOM"]), tuple(-x for x in ray(states["AfterAOM"]))
                )
                self.assertEqual(ray(states["O"]), tuple(-x for x in ray(source)))
                source[component] = 0

    def test_opposite_return_order_erases_frequency_shift_but_doubles_pointing_error(self):
        self.doc["maps"]["A1Return"]["params"]["order"] = -1
        output = self.trace(85, 1)["O"]
        self.assertEqual(output["freqShift"], 0)
        self.assertEqual(ray(output), (0, -1500, 0, -2000))

    def test_axial_placement_error_leaves_a_lateral_offset(self):
        # Move the AOM 1 mm away from the lens on both visits. An angle
        # check alone would miss the displaced beam at the return plane.
        for name in ("D1", "D4"):
            self.doc["maps"][name]["params"]["length"] = 101
        output = self.trace(85, 1)["O"]
        self.assertEqual(ray(output), (Q(-3, 2), 0, -2, 0))
        self.assertEqual((output["power"], output["freqShift"]), (49, 170))
