"""Single-axis checks with synthetic, vendor-neutral examples."""

import json
import unittest
from copy import deepcopy
from fractions import Fraction as Q

from hksop.library.motion import evaluate


def mechanism(**changes):
    spec = dict(
        axis="yaw",
        mode="indexed",
        mount="board",
        range=[-10, 10],
        step=1,
        live=False,
        hold=False,
        bases=["flat", "dovetail"],
        top="threaded",
        height_mm=62.5,
        stack_mm=12.5,
    )
    return {**spec, **changes}


def target(**changes):
    return {"axis": "yaw", "value": 0, **changes}


class Motion(unittest.TestCase):
    def check(self, expected, spec, requirements):
        result = evaluate(spec, requirements)
        self.assertEqual(result["state"], expected, result)
        self.assertIs(result["manufacturing_released"], False)
        self.assertEqual(bool(result["reasons"]), expected != "candidate")
        self.assertTrue(all(isinstance(s, str) for s in result["reasons"]))
        json.dumps(result, allow_nan=False)
        return result

    def test_simultaneous_requirements_and_metadata(self):
        spec = mechanism(extra={"annotation": "ignored"}, live=True)
        req = target(
            value=-10,
            mode="indexed",
            mount="board",
            base="dovetail",
            top="threaded",
            height_mm=Q(125, 2),
            stack_mm=Q(25, 2),
            live=True,
        )
        original = deepcopy((spec, req))
        self.assertEqual(self.check("candidate", spec, req)["unit"], "deg")
        self.assertEqual((spec, req), original)
        self.check("candidate", spec, dict(req, value=10, live=False))

    def test_bounds_and_exact_index_grid(self):
        spec = mechanism(axis="translation", range=[-0.05, 0.95], step=Q(1, 10))
        req = target(axis="translation", value=0.25)
        self.assertEqual(self.check("candidate", spec, req)["unit"], "mm")
        self.check("candidate", spec, dict(req, value=Q(19, 20)))
        for value in (-0.15, 1.05, 0.1, Q(1, 4) + Q(1, 10**25)):
            with self.subTest(value=value):
                self.check("incompatible", spec, dict(req, value=value))

    def test_continuous_scale_is_not_a_detent(self):
        req = target(axis="pitch", value=Q(1, 3))
        self.check("incompatible", mechanism(axis="pitch"), req)
        for step in (1, None):
            self.check("candidate", mechanism(axis="pitch", mode="continuous", step=step), req)
        self.check("unknown", mechanism(axis="pitch", step=None), req)

    def test_graduations_are_not_positioning_accuracy(self):
        req = target(accuracy=0.1)
        for mode in ("indexed", "continuous"):
            spec = mechanism(mode=mode, step=0.01)
            self.check("unknown", spec, req)
            self.check("unknown", dict(spec, accuracy=None), req)
            self.check("candidate", dict(spec, accuracy=Q(1, 10)), req)
            self.check("candidate", dict(spec, accuracy=0.05), req)
            self.check("incompatible", dict(spec, accuracy=0.2), req)

    def test_conflicts_override_missing_evidence(self):
        for field, value in (
            ("axis", "pitch"),
            ("value", 11),
            ("mode", "continuous"),
            ("mount", "side"),
            ("mount", "post"),
            ("live", True),
            ("height_mm", 63),
            ("stack_mm", 13),
            ("base", "threaded"),
            ("top", "flat"),
        ):
            with self.subTest(field=field):
                req = target(accuracy=1, **{field: value})
                self.check("incompatible", mechanism(), req)

    def test_undocumented_dimensions_and_interfaces(self):
        spec = mechanism(height_mm=None, stack_mm=None, top=None, bases=[])
        self.check("candidate", spec, target())
        for field, value in (("height_mm", 0), ("stack_mm", 0), ("base", "flat"), ("top", "flat")):
            with self.subTest(field=field):
                self.check("unknown", spec, target(**{field: value}))
        for name in ("height_mm", "stack_mm", "top", "bases"):
            del spec[name]
        self.check("unknown", spec, target(height_mm=50, base="flat"))

    def test_hold_always_blocks_selection(self):
        for request in (target(), target(accuracy=1), target(value=12)):
            result = self.check("blocked", mechanism(hold=True), request)
            self.assertIn("hold", result["reasons"][0])

    def test_invalid_requests(self):
        for request in (
            None,
            {"value": 0},
            {"axis": "yaw"},
            target(axis="roll"),
            target(axis=["yaw", "pitch"]),
            target(pitch=1),
            target(axes=["yaw"]),
            target(value=False),
            target(value=float("nan")),
            target(value=float("inf")),
            target(value="1"),
            target(accuracy=-1),
            target(accuracy=None),
            target(live=1),
            target(top=""),
            target(base="a\nb"),
            target(mount="rail"),
            target(mode="relative"),
            target(stack_mm=-1),
        ):
            with self.subTest(request=request), self.assertRaises(ValueError):
                evaluate(mechanism(), request)

    def test_invalid_specs(self):
        for spec in (
            {},
            mechanism(axis=None),
            mechanism(axis=["yaw", "pitch"]),
            mechanism(mode=None),
            mechanism(mount=None),
            mechanism(live=0),
            mechanism(hold="false"),
            mechanism(range=[2, -2]),
            mechanism(range=[0, 0]),
            mechanism(range=[0, 1, 2]),
            mechanism(range=[False, 1]),
            mechanism(step=0),
            mechanism(step=float("nan")),
            mechanism(height_mm=-1),
            mechanism(accuracy=False),
            mechanism(top=1),
            mechanism(bases="flat"),
            mechanism(bases=["flat", "flat"]),
            mechanism(bases=[{}]),
        ):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                evaluate(spec, target())
        for key in ("axis", "mode", "mount", "live", "hold", "range"):
            spec = mechanism()
            del spec[key]
            with self.subTest(missing=key), self.assertRaises(ValueError):
                evaluate(spec, target())
