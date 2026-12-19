"""Synthetic checks for a horizontal, axis-aligned mirror."""

import json
import math
import unittest
from copy import deepcopy
from fractions import Fraction as Q

from hksop.library.reflection import solve

BOARD = {"board_mm": [140, 140, 8]}
START = {"p_mm": [40, 100, 32], "dir": [Q(3, 5), Q(-4, 5), 0]}
END = {"p_mm": [88, 84, 32], "dir": [0.6, 0.8, 0]}


class Reflection(unittest.TestCase):
    def test_rotations_and_fraction_inputs(self):
        def rotate(v, turns):
            x, y, z = v
            for _ in range(turns):
                x, y = -y, x
            return [x, y, z]

        for turns in range(4):
            with self.subTest(turns=turns):
                ports = []
                for endpoint in (START, END):
                    x, y, z = endpoint["p_mm"]
                    a, b, _ = rotate([x - 70, y - 70, 0], turns)
                    ports.append(dict(p_mm=[70 + a, 70 + b, z], dir=rotate(endpoint["dir"], turns)))
                prior = deepcopy(ports)
                r = solve(*ports, BOARD)
                self.assertEqual(ports, prior)
                self.assertEqual(r["state"], "candidate", r)
                self.assertEqual(r["normal"], rotate([0, 1, 0], turns))
                self.assertEqual(r["normal_az_deg"], (90 + turns * 90) % 360)
                dx, dy, _ = rotate([0, -10, 0], turns)
                self.assertLess(math.dist(r["point_mm"], [70 + dx, 70 + dy, 32]), 1e-10)
                self.assertAlmostEqual(r["angular_error_deg"], 0)
                self.assertAlmostEqual(r["landing_error_mm"], 0)
                json.dumps(r, allow_nan=False)

    def unknown(self, a=START, b=END, c=BOARD):
        r = solve(a, b, c)
        self.assertEqual(r["state"], "unknown", r)
        self.assertTrue(r["reason"])

    def test_degenerate_backward_and_outside(self):
        self.unknown(b=dict(END, dir=START["dir"]))
        self.unknown(b=dict(END, dir=[-0.6, 0.8, 0]))
        self.unknown(b=dict(END, dir=[-0.6, -0.8, 0]))
        self.unknown(b=dict(END, p_mm=[40, 100, 32]))
        self.unknown(b=dict(END, p_mm=[150, 100, 32]))
        self.unknown(a=dict(START, p_mm=[10, 10, 32]), b=dict(END, p_mm=[120, 10, 32]))
        self.unknown(a=dict(START, dir=[1, 0, 0]), b=dict(END, dir=[0, -1, 0]))
        self.unknown(a=dict(START, dir=[0.6, 0, 0.8]))

    def test_input_and_output_limits(self):
        self.unknown(c=dict(BOARD, min_height_mm=40))
        self.unknown(c=dict(BOARD, nominal_axis_mm=30, allowed_height_deviation_mm=1))
        self.unknown(b=dict(END, p_mm=[88, 84, 32.1]))
        self.unknown(a=dict(START, wavelength_nm=635), b=dict(END, wavelength_nm=633))
        self.unknown(a=dict(START, power_mW=5), b=dict(END, min_power_mW=6))
        self.unknown(b=dict(END, power_mW=3, min_power_mW=4))

    def test_direction_and_landing_measured_independently(self):
        angle = math.atan2(0.8, 0.6) + 0.001
        b = dict(END, dir=[math.cos(angle), math.sin(angle), 0])
        c = dict(BOARD, port_tol_mm=0.04, angular_tol_deg=0.1)
        r = solve(START, b, c)
        self.assertEqual(r["state"], "candidate", r)
        self.assertAlmostEqual(r["angular_error_deg"], math.degrees(0.001))
        self.assertAlmostEqual(r["landing_error_mm"], 0.03, delta=0.0001)
        self.unknown(b=b, c=dict(c, port_tol_mm=0.01))
        self.unknown(b=b, c=dict(c, angular_tol_deg=0.01))

    def test_malformed(self):
        for bad in (
            None,
            {},
            dict(START, dir=[2, 0, 0]),
            dict(START, dir=[1, 0]),
            dict(START, p_mm=[1, False, 32]),
            dict(START, az_deg=55),
            dict(START, power_mW=-1),
            dict(START, wavelength_nm=float("inf")),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                solve(bad, END, BOARD)
        for bad in (
            {},
            {"board_mm": [0, 80]},
            dict(BOARD, port_tol_mm=-1),
            dict(BOARD, angular_tol_deg="0"),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                solve(START, END, bad)
