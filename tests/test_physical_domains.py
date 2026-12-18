"""Physical state checks for exact bench analyses and rewrite search."""

import unittest
from fractions import Fraction as Q

from hksop.design.search import search
from hksop.engine.analysis import diagnose, solve_checked
from hksop.engine.pipeline import compile_case
from hksop.engine.point import evaluate
from hksop.language import core


def bench(state, op="bench_coupler", **params):
    outputs = ["A", "B"] if op == "bench_pbs" else ["A"]
    return {
        "format": core.FORMAT,
        "id": "Probe",
        "mode": "candidate",
        "root": "G",
        "vectors": {"I": {"v": state}, **{name: {} for name in outputs}},
        "maps": {
            "G": {
                "op": op,
                "in": ["I"],
                "out": outputs,
                "params": dict(fields=list(state), **params),
            }
        },
        "constraints": [dict(use="accept", lhs="A.power", cmp=">=", rhs=0)],
    }


def split(shared):
    doc = bench({"power": 5}, eta=1)
    doc["vectors"]["I"]["shared"] = shared
    doc["vectors"]["B"] = {}
    stage = doc["maps"]["G"]
    doc["maps"] = {
        "G": {"op": "group", "in": ["I"], "out": ["A", "B"], "children": ["M", "N"]},
        "M": stage,
        "N": dict(stage, out=["B"]),
    }
    doc["constraints"] = [dict(use="accept", lhs=["+", "A.power", "B.power"], cmp="==", rhs=10)]
    return doc


class PhysicalDomains(unittest.TestCase):
    def test_shared_flag_cannot_duplicate_beam(self):
        for shared in (True, False):
            with self.subTest(shared=shared), self.assertRaises(ValueError):
                compile_case(split(shared), ["bench@1"])
        result = search(dict(document=split(True), rules={}))
        self.assertEqual(result["state"], "unknown")
        self.assertIsNone(result["selected"])

    def test_shared_reference_state_is_legal(self):
        doc = split(True)
        doc["vectors"]["I"]["v"] = {"da": 2, "dx": 0}
        for key in ("M", "N"):
            doc["maps"][key].update(op="bench_space", params=dict(fields=["dx", "da"], length=100))
        doc["constraints"] = [dict(use="accept", lhs="A.da", cmp="==", rhs="B.da")]
        self.assertEqual(
            solve_checked(compile_case(doc, ["bench@1"]))["accept"][0]["state"], "pass"
        )

    def test_shared_nonoptical_label_remains_readable(self):
        doc = split(True)
        doc["units"] = {"tag": "1"}
        doc["vectors"]["I"]["v"] = {"tag": ["lit", "ready"]}
        for key, out in (("M", "A"), ("N", "B")):
            doc["maps"][key] = {
                "op": "expr",
                "in": ["I"],
                "out": [out],
                "expr": {out + ".tag": "I.tag"},
            }
        doc["constraints"] = [dict(use="accept", lhs="A.tag", cmp="==", rhs="B.tag")]
        result = evaluate(compile_case(doc))
        self.assertTrue(result["comparisons"][0]["satisfied"])

    def test_unobserved_pbs_arm_invalid_under_noise(self):
        doc = bench(dict(power=1, s1="@e", s2=0, s3=0), "bench_pbs")
        doc["factors"] = {"e": dict(role="noise", unit="mW", value=0, range=[0, 2])}
        c = compile_case(doc, ["bench@1"])
        report = diagnose(c, targets=["A.power"])
        self.assertEqual(report["locked_domain"], "unknown")
        self.assertEqual(report["accept"][0]["state"], "unknown")
        self.assertEqual(report["robust"]["state"], "unknown")
        self.assertEqual(solve_checked(c)["accept"][0]["state"], "unknown")
        self.assertEqual(search(dict(document=doc, rules={}))["state"], "unknown")

    def test_stokes_norm_detected_even_when_each_component_is_in_range(self):
        doc = bench(dict(power=1, s1="@x", s2="@y", s3=0), eta=1)
        doc["factors"] = {k: dict(role="noise", unit="mW", value=0, range=[0, 1]) for k in "xy"}
        self.assertEqual(diagnose(compile_case(doc, ["bench@1"]))["robust"]["state"], "unknown")
        doc["factors"]["x"]["range"][1] = Q(3, 5)
        doc["factors"]["y"]["range"][1] = Q(4, 5)
        self.assertEqual(diagnose(compile_case(doc, ["bench@1"]))["robust"]["state"], "pass")

    def test_correlated_stokes_components_share_one_noise_coordinate(self):
        doc = bench(dict(power="@e", s1="@e", s2=0, s3=0), eta=1)
        doc["factors"] = {"e": dict(role="noise", unit="mW", value=1, range=[0, 2])}
        result = diagnose(compile_case(doc, ["bench@1"]))
        self.assertEqual(result["locked_domain"], "pass")
        self.assertEqual(result["robust"]["state"], "pass")

    def test_window_does_not_hide_invalid_stokes_at_zero_power(self):
        doc = bench(dict(power="@e", s1=1, s2=0, s3=0), eta=1)
        doc["factors"] = {"e": dict(role="noise", unit="mW", value=1, range=[-1, 1])}
        doc["constraints"].append(dict(use="window", lhs="@e", cmp=">=", rhs=0))
        result = solve_checked(compile_case(doc, ["bench@1"]))
        self.assertEqual(result["locked_domain"], "unknown")
        self.assertEqual(result["accept"][0]["state"], "unknown")

    def test_positive_fields_exclude_zero_even_at_one_endpoint(self):
        for state, unit in [({"lambda": "@v"}, "nm"), (dict(qRe=0, qIm="@v"), "mm")]:
            with self.subTest(state=state):
                doc = bench(dict(state, power=1), eta=1)
                doc["factors"] = {"v": dict(role="noise", unit=unit, value=1, range=[0, 1])}
                result = diagnose(compile_case(doc, ["bench@1"]))
                self.assertEqual(result["robust"]["state"], "unknown")
                self.assertIn("physical_issue", result)

    def test_invalid_candidate_cannot_serve_as_nominal_witness(self):
        doc = bench(dict(power="@p"), eta=1)
        doc["factors"] = {"p": dict(role="control", unit="mW", value=1, range=[-1, 1])}
        doc["constraints"] = [dict(use="target", lhs="A.power", cmp="==", rhs=-1)]
        c = compile_case(doc, ["bench@1"])
        for report in (diagnose(c), solve_checked(c)):
            self.assertEqual(report["targets"], "unknown")
            self.assertIsNone(report["witness"])
        self.assertEqual(search(dict(document=doc, rules={}))["state"], "unknown")

    def test_candidate_rechecks_noise_at_new_setting(self):
        doc = bench(dict(power=["+", "@p", "@e"]), eta=1)
        doc["factors"] = {
            "p": dict(role="control", unit="mW", value=1, range=[0, 1]),
            "e": dict(role="noise", unit="mW", value=0, range=[-1, 1]),
        }
        doc["constraints"] = [
            dict(use="target", lhs="A.power", cmp="==", rhs=0),
            dict(use="accept", lhs="A.power", cmp="<=", rhs=2),
        ]
        report = diagnose(compile_case(doc, ["bench@1"]))
        self.assertEqual(report["locked_domain"], "pass")
        self.assertEqual(report["at_witness"]["locked_domain"], "unknown")
        self.assertEqual(report["robust"]["state"], "unknown")
        self.assertIsNone(report["robust"]["witness"])

    def test_new_setting_can_repair_the_physical_domain(self):
        doc = bench(dict(power=["+", "@p", "@e"]), eta=1)
        doc["factors"] = {
            "p": dict(role="control", unit="mW", value=0, range=[0, 1]),
            "e": dict(role="noise", unit="mW", value=0, range=[-1, 1]),
        }
        report = diagnose(compile_case(doc, ["bench@1"]))
        self.assertEqual(report["locked_domain"], "unknown")
        self.assertEqual(report["robust"]["state"], "pass")
        self.assertEqual(report["robust"]["witness"], {"p": 1})
