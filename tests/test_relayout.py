"""Physical gap search. Exercises exact geometry enumeration without a CAD installation."""

import unittest
from copy import deepcopy
from fractions import Fraction
from importlib.resources import files
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from hksop.language import core
from hksop.realization import alternatives, pipeline

PITCH = Fraction(25, 2)


def relay(**config):
    req = core.loads(files("hksop.realization").joinpath("relay.json").read_text(encoding="utf-8"))
    req["placement"]["search"] = config
    return req


def positions(req):
    return [change for _, change in alternatives.layouts(req)]


class Relayout(unittest.TestCase):
    def test_activation_and_invalid_stations(self):
        for setup in (None, {}, {"stations": {"L": {"record": "explicit"}}}):
            self.assertFalse(alternatives.enabled(setup))
        self.assertTrue(alternatives.enabled({"search": {}}))
        self.assertTrue(alternatives.enabled({"stations": {"L": {"auto": True}}}))
        for stations in (
            [],
            "L",
            {"L": None},
            {"bad/id": {}},
            {"L": {"auto": 1}},
            {"L": {"auto": False}},
            {f"L{i}": {} for i in range(97)},
        ):
            with self.subTest(stations=stations), self.assertRaises(ValueError):
                alternatives.enabled({"search": {}, "stations": stations})

    def test_budget_is_a_bounded_integer(self):
        self.assertEqual(alternatives.budget({}), 32)
        for n in (1, 256):
            self.assertEqual(alternatives.budget({"search": {"budget": n}}), n)
        for config in (
            None,
            [],
            {"limit": 3},
            *({"budget": v} for v in (0, -1, 257, True, "3", 1.5)),
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                alternatives.budget({"search": config})

    def test_explicit_axes_and_slide_are_independent(self):
        req = relay(lengths_mm={"D3": [60, 90]}, movable={"L1": 1})
        before = deepcopy(req)
        results = list(alternatives.layouts(req))
        expected = [
            dict(D1=100 + s * PITCH, D2=200 - s * PITCH, D3=d) for d in (60, 90) for s in (0, 1, -1)
        ]
        self.assertEqual([change for _, change in results], expected)
        for trial, changed in results:
            self.assertNotIn("search", trial["placement"])
            maps = trial["document"]["maps"]
            self.assertEqual(changed, {k: maps[k]["params"]["length"] for k in changed})
            self.assertEqual(maps["L1"], before["document"]["maps"]["L1"])
        results[0][0]["placement"]["stations"].clear()
        self.assertTrue(results[1][0]["placement"]["stations"])
        self.assertEqual(req, before)

    def test_shared_gap_combines_both_moves_before_checking_positivity(self):
        # Compare both request orders against independent exhaustive kinematics.
        shifts = [0, 1, -1, 2, -2]
        for order in (("L1", "L2"), ("L2", "L1")):
            for middle in (PITCH, PITCH + Fraction(1, 100), 2 * PITCH):
                req = relay(movable=dict.fromkeys(order, 2))
                req["document"]["maps"]["D2"]["params"]["length"] = middle
                expected = []
                for point in product(shifts, repeat=2):
                    move = dict(zip(order, point, strict=True))
                    x, y = PITCH * move["L1"], PITCH * move["L2"]
                    if middle + y - x > 0:
                        expected.append(dict(D1=100 + x, D2=middle + y - x, D3=100 - y))
                with self.subTest(order=order, middle=middle):
                    self.assertEqual(positions(req), expected)

    def test_prunes_zero_and_reversed_gaps_without_consuming_trials(self):
        req = relay(movable={"L1": 128, "L2": 128})
        for name in ("D1", "D2", "D3"):
            req["document"]["maps"][name]["params"]["length"] = PITCH
        self.assertEqual(positions(req), [dict.fromkeys(("D1", "D2", "D3"), PITCH)])
        req["document"]["maps"]["D1"]["params"]["length"] = 2 * PITCH
        self.assertEqual(
            positions(req),
            [
                dict(D1=2 * PITCH, D2=PITCH, D3=PITCH),
                dict(D1=PITCH, D2=2 * PITCH, D3=PITCH),
                dict(D1=PITCH, D2=PITCH, D3=2 * PITCH),
            ],
        )

    def test_invalid_nominal_pitch_gap_and_explicit_values(self):
        for bad in (-5, 0, True, "@unknown"):
            for where in ("pitch", "length", "choice"):
                req = relay(movable={"L1": 1}, lengths_mm={"D3": [50]})
                if where == "pitch":
                    req["placement"]["board"]["pitch_mm"] = bad
                elif where == "length":
                    req["document"]["maps"]["D1"]["params"]["length"] = bad
                else:
                    req["placement"]["search"]["lengths_mm"]["D3"].append(bad)
                with self.subTest(bad=bad, where=where), self.assertRaises(ValueError):
                    next(alternatives.layouts(req))

    def test_invalid_axis_targets_do_not_silently_enable_fixed_layout(self):
        configs = [
            {"lengths_mm": {"D1": []}},
            {"lengths_mm": {"D2": [1] * 257}},
            {"lengths_mm": {"L1": [5]}},
            {"lengths_mm": {"D2": [100]}, "movable": {"L2": 1}},
            {"movable": []},
            {"movable": {"absent": 1}},
            {"movable": {"D1": 1}},
            {"movable": {"System": 1}},
            *({"movable": {"L1": n}} for n in (0, 129, True, "1")),
        ]
        for config in configs:
            with self.subTest(config=config), self.assertRaises(ValueError):
                next(alternatives.layouts(relay(**config)))

    def test_pipeline_limits_trials_and_never_selects_unverified_station(self):
        req = relay(movable={"L1": 3}, budget=2)
        with (
            TemporaryDirectory() as tmp,
            patch("hksop.storage.library.attached", return_value=None),
        ):
            folder = Path(tmp) / "bundle"
            report = pipeline.build(req, folder)
            search = core.loads((folder / "selection.json").read_text(encoding="utf-8"))
        self.assertEqual(report["state"], "unknown")
        self.assertEqual(len(search["trials"]), 2)
        self.assertIsNone(search["chosen_trial"])
        self.assertNotIn("03-assembly.step", report["files"])
