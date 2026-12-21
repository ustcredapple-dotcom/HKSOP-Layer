"""Recover ideal waveplate settings from power flows, preserving axis identity."""

import unittest
from copy import deepcopy
from fractions import Fraction as Q

from hksop.tools import run


def splitter():
    doc = run("example", {"name": "polarizer"})["request"]["document"]
    del doc["constraints"]
    return doc


def cascade(shared=False, side="T"):
    doc = splitter()
    doc["vectors"].update(H2={}, C={}, B={})
    node = doc["maps"]
    other = "T" if side == "R" else "R"
    node["Module"]["children"].extend(["W2", "P2"])
    node["Module"]["out"] = [other, "B", "C"]
    node["W2"] = deepcopy(node["Waveplate"])
    if not shared:
        doc["factors"]["theta2"] = doc["factors"]["theta"].copy()
        node["W2"]["params"]["axis"] = "@theta2"
    node["W2"]["in"] = [side]
    node["W2"]["out"] = ["H2"]
    node["P2"] = deepcopy(node["Splitter"])
    node["P2"]["in"] = ["H2"]
    node["P2"]["out"] = ["C", "B"]
    return doc


def joint(doc, ranges, values=None, tolerances=None):
    q = dict(
        document=doc,
        requests={k + ".power": v if isinstance(v, list) else [v, v] for k, v in ranges.items()},
    )
    if values is not None:
        q["values"] = {k + ".power": v for k, v in values.items()}
    if tolerances is not None:
        q["tolerances"] = {k + ".power": v for k, v in tolerances.items()}
    return run("joint", q)


class PowerTree(unittest.TestCase):
    def test_one_setting_from_guide(self):
        doc = splitter()
        before = deepcopy(doc)
        r = joint(doc, {"R": [0, 90]}, values={"R": 30})
        self.assertEqual(r["state"], "pass")
        self.assertEqual(r["fields"]["R.power"]["guaranteed_centers"], [0, 90])
        self.assertEqual(r["setting"]["sin_squared_2theta"]["theta"], Q(1, 3))
        self.assertAlmostEqual(r["setting"]["controls"]["theta"], 17.632194841377327)
        self.assertLess(r["setting"]["replay_error_mw"], 1e-12)
        self.assertEqual(doc, before)

    def test_fixed_power_marginals_and_joint(self):
        r = joint(splitter(), {"R": [0, 90], "T": [0, 90]})
        self.assertEqual(r["state"], "fail")
        for f in r["fields"].values():
            self.assertEqual(f["nominal_range"], [0, 90])
        self.assertNotEqual(sum(r["counterexample"].values()), 90)
        self.assertEqual(joint(splitter(), {"R": 60, "T": 60})["state"], "fail")
        self.assertEqual(joint(splitter(), {"R": 30, "T": 60})["state"], "pass")

    def test_equal_three_way(self):
        doc = cascade()
        r = joint(doc, {"R": 30, "B": 30, "C": 30})
        self.assertEqual(r["state"], "pass")
        row = r["policy"][0]
        self.assertEqual(row["sin_squared_2theta"], {"theta": Q(1, 3), "theta2": Q(1, 2)})
        self.assertAlmostEqual(row["controls"]["theta2"], 22.5)
        for k, v in row["controls"].items():
            doc["factors"][k]["value"] = v
        for v in run("trace", {"document": doc})["outputs"].values():
            self.assertAlmostEqual(v["power"], 30)

    def test_shared_actuator_cannot_equalize(self):
        r = joint(cascade(True), {"R": 30, "B": 30, "C": 30})
        self.assertEqual(r["state"], "fail")
        self.assertIn("shared", r["reason"])
        self.assertNotIn("policy", r)
        self.assertNotIn("fields", r)
        r = joint(cascade(True), {"R": 45, "B": 22.5, "C": 22.5})
        self.assertEqual(r["state"], "pass")
        self.assertEqual(r["policy"][0]["sin_squared_2theta"], {"theta": Q(1, 2)})

    def test_unforced_shared_setting_is_not_falsely_excluded(self):
        # A zero from the relaxed unused second arm need not be the only possible choice.
        self.assertEqual(joint(cascade(True), {"R": 45})["state"], "unknown")

    def test_dark_port_leaves_control_free(self):
        r = joint(cascade(), {"R": 90, "B": 0, "C": 0})
        self.assertEqual(r["policy"][0]["free_controls"], ["theta2"])
        doc = splitter()
        doc["vectors"]["A"]["v"].update(power=0, s1=0)
        row = joint(doc, {"T": 0, "R": 0})["policy"][0]
        self.assertEqual(row["free_controls"], ["theta"])
        self.assertEqual(joint(doc, {"T": 0, "R": 1})["state"], "fail")

    def test_s_polarized_branch_is_reversed(self):
        r = joint(cascade(side="R"), {"T": 30, "B": 45, "C": 15})
        row = r["policy"][0]
        self.assertEqual(row["sin_squared_2theta"], {"theta": Q(2, 3), "theta2": Q(1, 4)})
        self.assertAlmostEqual(row["controls"]["theta2"], 15)
        self.assertLess(row["replay_error_mw"], 1e-12)

    def test_propagation_inside_nested_module(self):
        doc = splitter()
        doc["vectors"]["At"] = {}
        node = doc["maps"]
        fields = node["Splitter"]["params"]["fields"]
        node["D"] = {
            "op": "bench_space",
            "in": ["H"],
            "out": ["At"],
            "params": {"fields": fields, "length": 5},
        }
        node["Splitter"]["in"] = ["At"]
        node["Branch"] = {"op": "group", "in": ["A"], "out": ["At"], "children": ["Waveplate", "D"]}
        node["Module"]["children"] = ["Branch", "Splitter"]
        r = joint(doc, {"R": 30, "T": 60})
        self.assertEqual(r["state"], "pass")
        self.assertLess(r["policy"][0]["replay_error_mw"], 1e-12)

    def test_power_constraints_and_interpolation(self):
        doc = cascade()
        doc["constraints"] = [dict(use="accept", lhs="C.power", cmp=">=", rhs=20)]
        r = joint(doc, {"R": [0, 40], "B": [0, 30]}, values={"R": 18, "B": 24})
        self.assertEqual(r["corners"], 4)
        self.assertEqual(r["setting"]["sin_squared_2theta"], {"theta": Q(1, 5), "theta2": Q(1, 3)})
        self.assertEqual(joint(doc, {"R": [0, 41], "B": [0, 30]})["state"], "fail")

    def test_nonideal_models_fail_closed(self):
        for name in ("partial", "travel", "eta", "axis_target", "aperture"):
            doc = splitter()
            if name == "partial":
                doc["vectors"]["A"]["v"]["s1"] = 20
            elif name == "travel":
                doc["factors"]["theta"]["range"] = [0, 20]
            elif name == "eta":
                doc["maps"]["Splitter"]["params"]["eta"] = 0.92
            elif name == "axis_target":
                doc["constraints"] = [dict(use="target", lhs="@theta", cmp="==", rhs=10)]
            else:
                doc["maps"]["Waveplate"]["params"]["aperture"] = {"radius_mm": 0.3, "clear_mm": 3}
            with self.subTest(name=name):
                self.assertEqual(joint(doc, {"R": 30})["state"], "unknown")
