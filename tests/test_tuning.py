"""Control capabilities belong to composed mappings, independently of ray state."""

import unittest
from copy import deepcopy
from fractions import Fraction as Q

from hksop.tools import run


class Tuning(unittest.TestCase):
    def setUp(self):
        self.request = run("example", {"name": "double_pass"})["request"]
        self.doc = self.request["document"]
        self.spec = self.request["tuning"]
        self.maps = self.doc["maps"]
        self.factors = self.doc["factors"]

    def tune(self):
        return run("tune", self.request)

    def fixed(self, k):
        self.factors[k].pop("range")
        self.factors[k]["role"] = "fixed"

    def test_infer_from_graph_without_supplied_goals_or_extra_beam_fields(self):
        before = deepcopy(self.doc)
        result = run("tune", {"document": self.doc})
        self.assertEqual(self.doc, before)
        self.assertEqual(result["state"], "pass")
        self.assertIsNone(result["joint"])
        fields = result["mapping"]["fields"]
        self.assertEqual(fields["O.power"]["via"], ["F", "P"])
        self.assertEqual(fields["O.power"]["jacobian"], {"F": Q(-4, 5), "P": 64})
        self.assertEqual(fields["O.freqShift"]["terms"], [{"powers": {"F": 1}, "coefficient": 2}])
        self.assertEqual(fields["O.freqShift"]["via"], ["F"])
        trace = run("trace", {"document": self.doc})["outputs"]["O"]
        self.assertEqual(trace.keys(), self.doc["vectors"]["I"]["v"].keys())
        for name, row in fields.items():
            self.assertEqual(trace[name.split(".")[1]], row["value"])
        self.assertFalse(result["manufacturing_released"])

    def test_driver_compensation_and_common_range(self):
        result = self.tune()
        self.assertEqual(result["state"], "pass")
        self.assertEqual(result["local"]["rank"], 2)
        self.assertEqual(result["local"]["axes"], ["F", "P"])
        self.assertEqual(result["joint"]["common_range"], [0, 49])
        self.assertTrue(result["joint"]["exact"])
        rows = result["mapping"]["fields"]
        self.assertEqual(rows["O.power"]["range"], [0, 81])
        self.assertEqual(rows["AfterAOM.da"]["range"], [-750, 750])
        self.assertEqual(rows["AfterAOM.db"]["range"], [-1000, 1000])
        self.assertTrue(all(not rows[k]["tunable"] for k in self.spec["hold"]))
        self.assertEqual(
            [s["settings"] for s in result["stages"]],
            [{"F": 80, "P": Q(1, 2)}, {"F": 85, "P": Q(4, 7)}, {"F": 85, "P": Q(1, 2)}],
        )
        for s in result["stages"]:
            for k, v in s["settings"].items():
                self.factors[k]["value"] = v
            trace = run("trace", {"document": self.doc})["outputs"]["O"]
            self.assertEqual(trace["power"], s["actual"]["O.power"])
            self.assertEqual(trace["freqShift"], s["actual"]["O.freqShift"])

    def test_cartesian_product_of_marginals_is_infeasible(self):
        self.spec["ranges"] = {"O.power": [10, 60], "O.freqShift": [150, 170]}
        result = self.tune()
        self.assertEqual(result["state"], "fail")
        self.assertEqual(result["joint"]["counterexample"], {"O.power": 60, "O.freqShift": 170})
        self.assertEqual(result["joint"]["enclosure_at_counterexample"], (0, 49))
        self.spec["ranges"]["O.freqShift"] = [150, 160]
        self.assertEqual(self.tune()["joint"]["common_range"], [0, 64])

    def test_fixed_carrier_does_not_create_a_sweep(self):
        self.fixed("F")
        r = self.tune()
        self.assertEqual(r["state"], "fail")
        f = r["mapping"]["fields"]
        self.assertEqual(f["O.freqShift"]["range"], [160, 160])
        self.assertFalse(f["O.freqShift"]["tunable"])
        self.assertTrue(f["O.power"]["tunable"])
        self.assertEqual(r["local"]["rank"], 1)
        self.fixed("P")
        r = self.tune()
        self.assertFalse(r["mapping"]["fields"]["O.power"]["tunable"])
        self.assertEqual(r["local"]["rank"], 0)

    def test_two_varying_fields_can_have_one_knob(self):
        self.fixed("P")
        self.spec["ranges"]["O.power"] = [13, 19]
        r = self.tune()
        for k in ("O.power", "O.freqShift"):
            self.assertEqual(r["mapping"]["fields"][k]["via"], ["F"])
        self.assertEqual(r["local"]["rank"], 1)
        self.assertEqual(r["joint"]["state"], "fail")
        self.assertEqual(r["stages"][1]["state"], "fail")

    def test_flat_efficiency_and_stationary_working_point(self):
        self.factors["P"]["value"] = 0
        r = self.tune()
        self.assertEqual(r["local"]["rank"], 1)
        self.assertFalse(r["local"]["interior"])
        self.assertTrue(r["mapping"]["fields"]["O.power"]["tunable"])
        self.assertEqual(r["joint"]["state"], "pass")
        for k in ("A1Forward", "A1Return"):
            self.maps[k]["params"]["calibration"]["eta"] = [[0.7, 0.7], [0.7, 0.7]]
        r = self.tune()
        self.assertFalse(r["mapping"]["fields"]["O.power"]["tunable"])
        self.assertEqual(r["joint"]["state"], "fail")

    def test_return_order_and_geometry_are_inferred(self):
        self.maps["A1Return"]["params"]["order"] = -1
        r = self.tune()
        self.assertEqual(r["mapping"]["fields"]["O.freqShift"]["range"], [0, 0])
        self.assertEqual(r["hold"]["O.da"]["state"], "fail")
        self.maps["A1Return"]["params"]["order"] = 1
        for name in ("D1", "D4"):
            self.maps[name]["params"]["length"] = 101
        r = self.tune()
        self.assertEqual(r["hold"]["O.da"]["state"], "pass")
        self.assertEqual(r["hold"]["O.dx"]["state"], "fail")
        self.assertEqual(r["state"], "fail")

    def test_signed_reference_and_arbitrary_root_name(self):
        self.doc["vectors"]["I"]["v"]["freqShift"] = 3
        self.maps["Custom"] = self.maps.pop(self.doc["root"])
        self.doc["root"] = "Custom"
        for k in ("A1Forward", "A1Return"):
            self.maps[k]["params"]["order"] = -1
        self.spec["ranges"]["O.freqShift"] = [-167, -147]
        del self.spec["stages"]
        r = self.tune()
        self.assertEqual(r["state"], "pass")
        self.assertEqual(r["mapping"]["fields"]["O.freqShift"]["jacobian"]["F"], -2)

    def test_missing_calibration_and_discrete_driver_are_not_certified(self):
        del self.maps["A1Return"]["params"]["calibration"]
        self.assertEqual(self.tune()["state"], "unknown")
        self.setUp()
        self.factors["F"].pop("range")
        self.factors["F"]["choices"] = [75, 80, 85]
        self.assertEqual(self.tune()["state"], "unknown")

    def test_target_stages_with_tolerance_or_impossible_demand(self):
        self.spec["stages"] = [
            {
                "name": "ramp",
                "targets": {"O.freqShift": 154, "O.power": 7},
                "tolerance": {"O.power": 0.0001},
            }
        ]
        r = self.tune()
        self.assertEqual(r["state"], "pass")
        self.assertLessEqual(abs(r["stages"][0]["actual"]["O.power"] - 7), Q(1, 10000))
        self.spec["stages"][0]["targets"]["O.power"] = 90
        self.assertEqual(self.tune()["stages"][0]["state"], "fail")

    def test_port_assertions_and_engineering_windows_are_not_lost(self):
        self.doc["vectors"]["O"]["v"] = {"da": 0}
        self.doc["constraints"] = [dict(use="window", lhs="O.power", cmp="<=", rhs=81)]
        self.assertEqual(self.tune()["state"], "pass")
        self.doc["constraints"][0]["rhs"] = 15
        r = self.tune()
        self.assertEqual(r["state"], "unknown")
        self.assertEqual(r["joint"]["state"], "unknown")
        self.assertEqual(r["constraints"][0]["state"], "fail")
        self.assertEqual(r["stages"][0]["state"], "unknown")

    def test_malformed_request(self):
        for patch in [
            {"ranges": {"O.power": [2, 1]}},
            {"format": "typo"},
            {"hold": {"O.f": [0, 1]}},
            {"stages": [{"name": "a", "targets": {"O.power": 5}, "tolerance": {"O.power": -1}}]},
            {"stages": self.spec["stages"] * 2},
            {"tunable": True},
        ]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                run("tune", {**self.request, "tuning": {**self.spec, **patch}})

    def test_zero_power_is_not_a_usable_frequency(self):
        self.fixed("P")
        self.factors["P"]["value"] = 0
        self.spec["ranges"].pop("O.power")
        self.spec["stages"] = [{"name": "dark", "targets": {"O.freqShift": 160}}]
        result = self.tune()
        self.assertEqual(result["joint"]["state"], "fail")
        self.assertEqual(result["stages"][0]["state"], "fail")
        row = result["mapping"]["fields"]["O.freqShift"]
        self.assertFalse(row["tunable"])
        self.assertIsNone(row["range"])
        self.factors["P"]["value"] = Q(1, 2)
        self.assertEqual(self.tune()["state"], "pass")

    def test_frequency_only_has_a_bright_sweep(self):
        del self.spec["ranges"]["O.power"]
        self.assertEqual(self.tune()["joint"]["state"], "pass")
        self.spec["ranges"]["O.power"] = [0, 2]
        self.assertEqual(self.tune()["joint"]["state"], "fail")

    def test_physical_validity_over_the_entire_domain(self):
        self.fixed("P")
        self.factors["P"]["value"] = 1
        self.doc["vectors"]["I"]["v"]["power"] = ["scale", 10, "MHz", "mW", ["-", "@F", 78]]
        self.assertEqual(self.tune()["state"], "unknown")

    def test_stage_must_respect_pointing(self):
        self.spec["hold"]["AfterAOM.da"] = [0, 0]
        r = self.tune()
        self.assertEqual(r["state"], "fail")
        self.assertNotEqual(r["joint"]["state"], "pass")
        self.assertEqual(r["stages"][0]["state"], "pass")
        self.assertNotEqual(r["stages"][1]["state"], "pass")
        self.assertNotIn("settings", r["stages"][1])
