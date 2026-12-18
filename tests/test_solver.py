"""Checks of exact graph reduction, reachability and universal acceptance."""

import unittest
from copy import deepcopy
from fractions import Fraction as Q

from hksop.engine import linear
from hksop.engine.analysis import diagnose
from hksop.engine.pipeline import compile_case
from hksop.engine.solver import arcs, lower, solve
from hksop.language import core


def factor(role="control", bounds=(-1, 1), value=0, unit="1"):
    return dict(role=role, unit=unit, value=value, range=list(bounds))


def rule(left, right=0, *, use="accept", cmp="==", tol=0, **extra):
    return dict(use=use, lhs=left, cmp=cmp, rhs=right, tol=tol, **extra)


def pair(*, periodic=False, role="control"):
    unit = "deg" if periodic else "1"
    declaration = dict(unit=unit, period=180) if periodic else unit
    bounds = (0, 180) if periodic else (-1, 1)
    return {
        "format": core.FORMAT,
        "mode": "candidate",
        "id": "Pair",
        "root": "G",
        "units": {"s": declaration},
        "factors": {"u": factor(role, bounds, unit=unit)},
        "vectors": {"I": {"v": {"s": "@u"}}, "A": {}, "B": {}},
        "maps": {
            "G": {
                "op": "expr",
                "in": ["I"],
                "out": ["A", "B"],
                "expr": {"A.s": "I.s", "B.s": ["neg", "I.s"]},
            }
        },
        "constraints": [],
    }


class RationalProjection(unittest.TestCase):
    def test_zero_dimensional_region_distinct_from_contradiction(self):
        self.assertEqual(linear.feasible(0, []), [])
        self.assertEqual(linear.project(0, [], []), (0, 0))
        self.assertIsNone(linear.feasible(0, [((), -1)]))
        self.assertIsNone(linear.project(0, [((), -1)], []))
        self.assertEqual(linear.rank([(), ()]), 0)

    def test_elimination_and_equality_substitution(self):
        # Nonnegative x,y with 2x+3y = 1. The endpoints give exact extrema.
        planes = [((-1, 0), 0), ((0, -1), 0), ((2, 3), 1), ((-2, -3), -1)]
        self.assertEqual(linear.project(2, planes, (1, -1)), (Q(-1, 3), Q(1, 2)))
        point = linear.feasible(2, planes)
        self.assertTrue(all(sum(a * x for a, x in zip(row, point)) <= rhs for row, rhs in planes))
        self.assertIsNone(linear.project(2, planes + [((-4, -6), -3)], (0, 1)))
        self.assertEqual(linear.rank([(1, 1), (1, 1 + Q(1, 10**50))]), 2)
        with self.assertRaises(ValueError):
            linear.project(2, [], (1, 2))
        with self.assertRaises(ValueError):
            linear.rank([(1,), (1, 2)])


class GraphSolver(unittest.TestCase):
    def test_exact_scaling_units_and_replay(self):
        doc = pair()
        doc["units"]["x"] = "um"
        doc["factors"]["g"] = dict(role="fixed", unit="1", value=9)
        doc["maps"]["G"]["expr"] = {
            "B.s": ["/", "I.s", 2],
            "A.x": ["scale", Q(1, 3), "1", "um", ["*", "I.s", "@g"]],
        }
        doc["constraints"] = [rule("A.x", 2, use="target")]
        original = deepcopy(doc)
        ir = lower(doc)
        snapshot = deepcopy(ir)
        result = solve(ir)
        self.assertEqual(doc, original)
        self.assertEqual(ir, snapshot)
        self.assertEqual(solve(core.loads(core.dumps(ir))), result)
        self.assertEqual(result["rows"], ["A.x", "B.s"])
        self.assertEqual(result["J"], [[3], [Q(1, 2)]])
        self.assertEqual(result["fields"]["A.x"]["reach"], [-3, 3])
        self.assertEqual(result["witness"], {"u": Q(2, 3)})
        self.assertEqual(result["fields"]["A.x"]["value"], 0)

    def test_shared_axes_and_noise_are_not_duplicated(self):
        doc = pair()
        doc["factors"]["e"] = factor("noise", (-1, 1))
        doc["maps"]["G"]["expr"] = {
            "A.s": ["+", ["*", 2, "I.s"], "@e"],
            "B.s": ["-", "@e", ["*", 2, "I.s"]],
        }
        doc["constraints"] = [
            rule("A.s", 2, use="target"),
            rule("B.s", -2, use="target"),
            rule(["+", "A.s", "B.s"], tol=1),
            rule(["-", "A.s", "B.s"], 4),
        ]
        result = solve(lower(doc))
        self.assertEqual((result["J"], result["E"]), ([[2], [-2]], [[1], [1]]))
        self.assertEqual((result["controls"], result["noise"]), (["u"], ["e"]))
        self.assertEqual(result["rank"], 1)
        self.assertEqual(result["branches"]["A"], dict(rank=1, while_others_held=0))
        self.assertEqual(result["witness"], {"u": 1})
        self.assertEqual([c["lhs_minus_rhs"] for c in result["accept"]], [[-2, 2], [-4, -4]])
        self.assertEqual([c["state"] for c in result["accept"]], ["fail", "fail"])
        doc["factors"]["u"]["value"] = 1
        self.assertEqual(solve(lower(doc))["accept"][1]["state"], "pass")

    def test_fixed_travel_and_no_requested_goal(self):
        doc = pair()
        doc["factors"]["u"]["range"] = [0, 0]
        result = solve(lower(doc))
        self.assertEqual(result["controls"], [])
        self.assertEqual(result["targets"], "not_requested")
        self.assertIsNone(result["witness"])
        doc["constraints"] = [rule("A.s", use="target")]
        result = solve(lower(doc))
        self.assertEqual(result["targets"], "pass")
        self.assertEqual(result["witness"], {})

    def test_inequalities_and_joint_dimension(self):
        doc = pair()
        doc["factors"]["a"] = factor()
        doc["maps"]["G"]["expr"]["B.s"] = "@a"
        doc["constraints"] = [
            rule(["+", "@u", "@a"], use="domain"),
            rule("B.s", Q(1, 2), use="window", cmp=">="),
            rule("A.s", Q(-1, 2), use="target", cmp=">="),
            rule("B.s", Q(1, 2), cmp=">="),
        ]
        result = solve(lower(doc))
        self.assertEqual(result["controls"], ["a", "u"])
        self.assertEqual(result["rank"], 2)
        self.assertEqual(result["reachable_dimension"]["joint"], 1)
        self.assertEqual(result["reachable_dimension"]["branches"]["B"]["while_others_held"], 0)
        self.assertEqual(result["fields"]["A.s"]["reach_parts"], [[-1, Q(-1, 2)]])
        self.assertEqual(result["witness"], {"u": Q(-1, 2), "a": Q(1, 2)})
        self.assertEqual(result["locked_domain"], "fail")
        self.assertEqual(result["accept"][0]["state"], "unknown")
        self.assertTrue(result["conditional"])

    def test_acceptance_does_not_crop_the_noise_domain(self):
        doc = pair(role="noise")
        doc["constraints"] = [
            rule("A.s", Q(1, 2), cmp="<=", tol=Q(1, 2)),
            rule("A.s", Q(-1, 2), cmp=">=", tol=Q(49, 100)),
        ]
        result = solve(lower(doc))
        self.assertEqual([c["state"] for c in result["accept"]], ["pass", "fail"])
        self.assertEqual(result["fields"]["A.s"]["locked"], [-1, 1])
        self.assertEqual(result["fields"]["A.s"]["reach"], [0, 0])

    def test_periodic_joint_feasibility(self):
        doc = pair(periodic=True)
        goals = [rule(port, 45, use="target") for port in ("A.s", "B.s")]
        for goal in goals:
            self.assertEqual(solve(lower(dict(doc, constraints=[goal])))["targets"], "pass")
        doc["constraints"] = goals
        self.assertEqual(solve(lower(doc))["targets"], "fail")
        goals[1]["rhs"] = 135
        self.assertEqual(solve(lower(doc))["witness"], {"u": 45})

    def test_union_of_windows_keeps_gaps_and_isolated_settings(self):
        doc = pair(periodic=True)
        doc["constraints"] = [rule("A.s", use="window", tol=1), rule("A.s", 90, use="target")]
        result = solve(lower(doc))
        self.assertEqual(result["fields"]["A.s"]["reach_parts"], [[0, 1], [179, 180]])
        self.assertEqual(result["domains"], dict(nominal_parts=2, locked_parts=1))
        self.assertEqual(result["targets"], "fail")
        doc["constraints"][0]["tol"] = 0
        result = solve(lower(doc))
        self.assertEqual(result["rank"], 1)
        self.assertEqual(result["reachable_dimension"]["joint"], 0)
        self.assertEqual(result["fields"]["A.s"]["reach_parts"], [[0, 0], [180, 180]])

    def test_periodic_acceptance_interior_extrema_and_cut(self):
        doc = pair(periodic=True, role="noise")
        doc["constraints"] = [rule("A.s", tol=1)]
        for lo, hi, worst in [(179, 181, 1), (-181, -179, 1), (89, 91, 90), (-1, 179, 90)]:
            with self.subTest(interval=(lo, hi)):
                doc["factors"]["u"].update(value=lo, range=[lo, hi])
                check = solve(lower(doc))["accept"][0]
                self.assertEqual(check["worst_distance"], worst)
                self.assertEqual(check["state"], "pass" if worst <= 1 else "fail")
        self.assertEqual(
            arcs([(89, 90)], 180),
            [dict(lo=-90, hi=-90, hi_closed=True), dict(lo=89, hi=90, hi_closed=False)],
        )
        self.assertEqual(
            arcs([(-1, 1)], 180, signed=False),
            [dict(lo=0, hi=1, hi_closed=True), dict(lo=179, hi=180, hi_closed=False)],
        )

    def test_disjoint_noise_and_empty_domain(self):
        doc = pair(periodic=True, role="noise")
        doc["constraints"] = [rule("A.s", use="window", tol=1), rule("A.s", tol=1)]
        result = solve(lower(doc))
        self.assertEqual(result["accept"][0]["residual_parts"], [[0, 1], [179, 180]])
        self.assertEqual(result["accept"][0]["worst_distance"], 1)
        doc["constraints"].extend([rule("A.s", 90, use="domain"), rule("A.s", tol=90)])
        result = solve(lower(doc))
        self.assertEqual(result["locked_domain"], "fail")
        self.assertEqual(result["accept"][-1]["state"], "unknown")
        self.assertIsNone(result["reachable_dimension"]["joint"])

    def test_explicit_period_and_unwrapped_comparison(self):
        doc = pair(periodic=True, role="noise")
        doc["constraints"] = [rule(["+", "A.s", "B.s"], period=180), rule("A.s", period=None)]
        result = solve(lower(doc))
        self.assertEqual([c["state"] for c in result["accept"]], ["pass", "fail"])
        del doc["constraints"][0]["period"]
        with self.assertRaises(ValueError):
            lower(doc)

    def test_radians_and_implicit_vector_assertion(self):
        doc = pair()
        doc["units"]["s"] = dict(unit="rad", period="2*pi")
        doc["factors"]["u"] = dict(role="fixed", unit="rad", value={"$pi": [2, 1]})
        doc["vectors"]["A"]["v"] = {"s": 0}
        ir = lower(doc)
        self.assertEqual(ir["constraints"][0]["cmp"], "periodic_eq")
        self.assertEqual(ir["constraints"][0]["source"], "v")
        result = solve(ir)
        self.assertEqual(result["fields"]["A.s"]["wrapped_value"], 0)
        self.assertEqual(result["accept"][0]["state"], "pass")

    def test_mechanical_travel_remains_unwrapped(self):
        doc = pair(periodic=True)
        doc["maps"]["G"]["expr"]["A.s"] = ["*", 2, "I.s"]
        doc["constraints"] = [rule("A.s", Q(359, 2), use="target")]
        doc["factors"]["u"]["range"] = [0, 20]
        self.assertEqual(solve(lower(doc))["targets"], "fail")
        doc["factors"]["u"]["range"] = [-1, 20]
        self.assertEqual(solve(lower(doc))["witness"], {"u": Q(-1, 4)})

    def test_budget_exhaustion_is_not_a_proof(self):
        doc = pair(periodic=True)
        doc["factors"]["u"]["range"] = [0, 10**9]
        doc["constraints"] = [rule("A.s", use="target")]
        with self.assertRaises(core.Unknown):
            solve(lower(doc))

    def test_unsupported_inputs_remain_unproved(self):
        for expr in (["*", "@u", "@u"], ["/", 1, "@u"], ["abs", "I.s"], None, "*"):
            doc = pair()
            doc["maps"]["G"]["expr"]["A.s"] = expr
            with self.subTest(expr=expr), self.assertRaises(core.Unknown):
                lower(doc)
        for unsupported in (
            dict(role="control", unit="1", choices=[0, 1], value=0),
            factor("install"),
            factor("design"),
            dict(factor(), range=None),
        ):
            doc = pair()
            doc["factors"]["u"] = unsupported
            with self.assertRaises(core.Unknown):
                lower(doc)
        doc = pair()
        doc["contract"] = {"goals": [], "observe": []}
        with self.assertRaises(core.Unknown):
            lower(doc)
        doc = pair()
        doc["vectors"]["A"]["frame"] = "bench"
        doc["vectors"]["B"]["frame"] = "sensor"
        doc["constraints"] = [rule("A.s", "B.s")]
        with self.assertRaises(core.Unknown):
            lower(doc)

    def test_analysis_integration_with_distinct_nominal_and_robust_settings(self):
        doc = pair()
        doc["factors"]["e"] = factor("noise", (Q(-1, 4), Q(1, 4)))
        doc["maps"]["G"]["expr"]["A.s"] = ["+", "@u", "@e"]
        doc["constraints"] = [rule("A.s", use="target", cmp=">="), rule("A.s", 1, tol=Q(1, 4))]
        report = diagnose(compile_case(doc), targets=["A.s"])
        self.assertEqual(report["method"], "exact_affine")
        self.assertEqual(report["witness"], {"u": 0})
        self.assertEqual(report["accept"][0]["state"], "fail")
        self.assertEqual(report["robust"]["witness"], {"u": 1})
        self.assertEqual(report["robust"]["recheck"]["accept"][0]["state"], "pass")
        self.assertEqual(report["robust"]["counterexample"]["scope"], "nominal_witness")


if __name__ == "__main__":
    unittest.main()
