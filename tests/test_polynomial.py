"""Compare exact optical responses to independent working-point evaluations."""

import unittest
from fractions import Fraction as Q
from itertools import product

from hksop.engine.pipeline import compile_case
from hksop.engine.point import evaluate
from hksop.engine.polynomial import bounds, derivative, expand, value
from hksop.language import core


def double_pass():
    detune = ["scale", Q(1, 50), "MHz", "1", ["-", "@F", 75]]
    eta = ["*", "@P", ["-", Q(9, 10), detune]]

    def visit(src, dst):
        return {
            "in": [src],
            "out": [dst],
            "op": "expr",
            "expr": {
                dst + ".power": ["*", src + ".power", eta],
                dst + ".freqShift": ["+", src + ".freqShift", "@F"],
            },
        }

    return compile_case(
        {
            "format": core.FORMAT,
            "mode": "candidate",
            "id": "double_pass",
            "root": "path",
            "units": {"power": "mW", "freqShift": "MHz"},
            "factors": {
                "P": {"unit": "1", "role": "control", "range": [0, 1], "value": Q(1, 2)},
                "F": {"unit": "MHz", "role": "control", "range": [75, 85], "value": 80},
                "input": {"unit": "mW", "role": "fixed", "value": 1},
            },
            "vectors": {"I": {"v": {"power": "@input", "freqShift": 0}}, "T": {}, "O": {}},
            "maps": {
                "path": {"op": "group", "in": ["I"], "out": ["O"], "children": ["back", "out"]},
                "out": visit("I", "T"),
                "back": visit("T", "O"),
            },
        }
    )


class Expansion(unittest.TestCase):
    def test_double_pass(self):
        doc = double_pass()
        out = expand(doc, ["F", "P"], ["O.power", "O.freqShift"])
        self.assertEqual(out["O.freqShift"], {(1, 0): 2})
        power = out["O.power"]
        self.assertEqual(power, {(0, 2): Q(144, 25), (1, 2): Q(-12, 125), (2, 2): Q(1, 2500)})
        self.assertEqual(bounds(power, ((75, 85), (0, 1))), (0, Q(81, 100), True))
        for f, p in product([75, Q(159, 2), 85], [0, Q(1, 3), 1]):
            doc["factors"]["F"]["value"] = f
            doc["factors"]["P"]["value"] = p
            direct = evaluate(doc)["outputs"]["O"]
            for name, expected in direct.items():
                self.assertEqual(value(out["O." + name], (f, p)), expected)
        self.assertEqual(value(derivative(power, 0), (80, 1)), Q(-4, 125))
        self.assertEqual(value(derivative(power, 1), (80, 1)), Q(32, 25))

    def test_shared_passes_and_extra_expressions(self):
        extra = {
            "~0": ["-", "O.freqShift", ["*", 2, "T.freqShift"]],
            "~1": ["+", "O.power", ["neg", ["*", "T.power", "T.power"]]],
            "~2": ["/", "O.freqShift", ["+", 2, ["-", "@F", "@F"]]],
        }
        out = expand(double_pass(), ["P", "F"], [], expressions=extra)
        self.assertEqual(out, {"~0": {}, "~1": {}, "~2": {(0, 1): 1}})
        self.assertEqual(derivative(out["~0"], 1), {})
        self.assertEqual(bounds(out["~1"], ((0, 1), (75, 85))), (0, 0, True))

    def test_nominal_substitution_and_missing_value(self):
        doc = double_pass()
        self.assertEqual(expand(doc, ["P"], ["O.power"])["O.power"], {(2,): Q(16, 25)})
        self.assertEqual(expand(doc, [], ["O.power"])["O.power"], {(): Q(4, 25)})
        doc["factors"]["P"]["value"] = None
        with self.assertRaises(core.Unknown):
            expand(doc, ["F"], ["O.power"])
        self.assertIn((2,), expand(doc, ["P"], ["O.power"])["O.power"])

    def test_compiled_bench_aom(self):
        doc = double_pass()
        for name in ["out", "back"]:
            stage = doc["maps"][name]
            stage.pop("expr")
            stage["op"] = "bench_aom"
            stage["params"] = {
                "rf": "@F",
                "eta": "@P",
                "order": 1 if name == "out" else -1,
                "fields": ["power", "freqShift"],
            }
        out = expand(compile_case(doc, ["bench@1"]), ["P", "F"], ["O.power", "O.freqShift"])
        self.assertEqual(out, {"O.power": {(2, 0): 1}, "O.freqShift": {}})

    def test_only_requested_dependencies_are_expanded(self):
        doc = double_pass()
        for t in (["sqrt", "@P"], ["abs", "@P"], ["/", 1, "@P"], ["/", 0, 0], None):
            doc["maps"]["back"]["expr"]["O.power"] = ["*", "T.power", t]
            self.assertEqual(expand(doc, ["F"], ["O.freqShift"]), {"O.freqShift": {(1,): 2}})
            with self.assertRaises(core.Unknown):
                expand(doc, ["P"], ["O.power"])

    def test_input_errors_and_budgets(self):
        doc = double_pass()
        for controls in (["P", "P"], ["@P"], ["missing"]):
            with self.assertRaises(ValueError):
                expand(doc, controls, [])
        with self.assertRaises(ValueError):
            expand(doc, [], [], expressions={"O.power": 7})
        with self.assertRaises(core.Unknown):
            expand(doc, [], ["O.missing"])
        t = "@P"
        for _ in range(17):
            t = ["*", t, "@P"]
        with self.assertRaises(core.Unknown):
            expand(doc, ["P"], [], expressions={"~high": t})


class Ranges(unittest.TestCase):
    def test_point_boxes_and_interior_extremum(self):
        power = expand(double_pass(), ["P", "F"], ["O.power"])["O.power"]
        self.assertEqual(bounds(power, ((0, 0), (75, 85))), (0, 0, True))
        self.assertEqual(bounds(power, ((1, 1), (80, 80))), (Q(16, 25), Q(16, 25), True))
        square = {(2, 0): 1, (1, 1): -2, (0, 2): 1}
        self.assertEqual(bounds(square, ((-2, 3), (1, 1))), (0, 9, True))
        self.assertEqual(bounds({(): Q(1, 7)}, ()), (Q(1, 7), Q(1, 7), True))

    def test_enclosure_without_an_attainment_proof(self):
        p = {(2, 0): 1, (1, 1): -2, (0, 2): 1}
        lo, hi, exact = bounds(p, ((-2, 3), (-1, 4)))
        self.assertFalse(exact)
        self.assertLessEqual(lo, 0)
        self.assertGreaterEqual(hi, 36)
        for x, y in product(range(-2, 4), range(-1, 5)):
            self.assertTrue(lo <= value(p, (x, y)) <= hi)

    def test_affine_and_dimension_checks(self):
        p = {(1, 0): 3, (0, 1): -2, (0, 0): 4}
        self.assertEqual(bounds(p, ((1, 2), (-3, 1))), (5, 16, True))
        with self.assertRaises(ValueError):
            bounds(p, ((2, 1), (0, 1)))
        with self.assertRaises(ValueError):
            value(p, (1,))
        with self.assertRaises(ValueError):
            derivative(p, -1)
        with self.assertRaises(core.Unknown):
            bounds({(1,) * 15: 1}, ((0, 1),) * 15)
        affine = {(0,) * i + (1,) + (0,) * (31 - i): (-1) ** i for i in range(32)}
        self.assertEqual(bounds(affine, ((0, 1),) * 32), (-16, 16, True))

    def test_rational_bernstein_on_translated_box(self):
        p = {(3, 2): Q(2, 7), (2, 1): Q(3, 2), (0, 0): Q(-1, 5)}
        box = ((Q(2, 3), Q(4, 3)), (Q(1, 5), Q(2, 5)))
        lo, hi, exact = bounds(p, box)
        self.assertTrue(exact)
        self.assertEqual((lo, hi), tuple(value(p, corner) for corner in zip(*box)))
