"""Catalog ordering in direct synthesis requests."""

import json
import unittest
from copy import deepcopy
from importlib.resources import files

from hksop.design.document import Design
from hksop.design.synthesis import propose
from hksop.library.catalog import catalog


def fiber(wave=399):
    example = files("hksop").joinpath("examples", "fiber.json")
    spec = json.loads(example.read_text(encoding="utf-8"))
    spec["document"]["vectors"]["I"]["v"]["lambda"] = wave
    spec["requirements"]["steering"] = False
    return spec


def parts(result, kind):
    rows = Design.from_dict(result["design"]).view("parts")
    return [row for row in rows if row["kind"] == kind]


class SkuOrder(unittest.TestCase):
    def test_no_order_empty_or_irrelevant_are_identical(self):
        spec = fiber()
        original = propose(spec)
        self.assertEqual(original, propose(dict(spec, sku_order=[])))
        self.assertEqual(original, propose(dict(spec, sku_order=["PBS24-556"])))
        self.assertEqual(parts(original, "coupler")[0]["sku"], "ADFCA-11.0-APC")

    def test_eligible_first_then_original_order(self):
        spec = fiber(556)
        default = propose(spec)
        self.assertEqual(parts(default, "pbs")[0]["options"], ["PBS24-556", "PBS641"])
        spec["sku_order"] = ["ADFCA-7.5-APC", "PBS641", "ADFCA-2.0-APC", "BDM1-UVA"]
        snapshot = deepcopy(spec)
        preferred = propose(spec)
        self.assertEqual(spec, snapshot)
        self.assertEqual(preferred["output_mw"], default["output_mw"])
        self.assertEqual(preferred["angles_deg"], default["angles_deg"])
        rows = parts(preferred, "coupler")
        self.assertEqual(len(rows), 4)
        for row in rows:
            self.assertEqual(
                row["options"],
                ["ADFCA-7.5-APC", "ADFCA-2.0-APC", "ADFCA-11.0-APC", "ADFCA-4.6-APC"],
            )
            self.assertEqual(row["sku"], row["options"][0])
            self.assertEqual(row["source"], catalog()[row["sku"]]["source"])
        self.assertEqual(parts(preferred, "pbs")[0]["options"], ["PBS641", "PBS24-556"])
        self.assertEqual(parts(preferred, "mirror")[0]["options"], ["BDM1-UVA", "BDM1-A"])
        hardware = {m.get("hardware") for m in preferred["design"]["document"]["maps"].values()}
        self.assertIn("PBS641/P1", hardware)
        self.assertIn("ADFCA-7.5-APC/IN", hardware)

    def test_wrong_band_and_wrong_diameter_cannot_be_promoted(self):
        spec = fiber(399)
        # BDM1-A starts at 400 nm. BDM05-UVA is only 12.7 mm across.
        spec["sku_order"] = ["BDM1-A", "BDM05-UVA", "PBS24-556", "LBC1"]
        result = propose(spec)
        self.assertEqual(parts(result, "mirror")[0]["options"], ["BDM1-UVA"])
        self.assertEqual(parts(result, "pbs")[0]["options"], ["PBS24-399"])
        self.assertEqual(parts(result, "dump")[0]["options"], ["LBT1"])

    def test_no_eligible_part_remains_unresolved(self):
        spec = fiber(369)
        spec["sku_order"] = ["PBS24-399", "PBS641"]
        result = propose(spec)
        self.assertIn("P1", result["unresolved"])
        row = parts(result, "pbs")[0]
        self.assertEqual(row["options"], [])
        self.assertIsNone(row["sku"])
        self.assertEqual(row["status"], "unresolved")

    def test_invalid_order_rejected_even_before_power_failure(self):
        spec = fiber()
        spec["requirements"]["input_efficiency"] = 0.1
        self.assertEqual(propose(spec)["reason"], "passive_power_bound")
        invalid = (
            None,
            False,
            "PBS641",
            ("PBS641",),
            {},
            [""],
            [None],
            [{}],
            [1],
            ["unknown"],
            ["PBS641 "],
            ["PBS641", "BDM1-A", "PBS641"],
        )
        for order in invalid:
            with self.subTest(order=order), self.assertRaisesRegex(ValueError, "sku_order"):
                propose(dict(spec, sku_order=order))
