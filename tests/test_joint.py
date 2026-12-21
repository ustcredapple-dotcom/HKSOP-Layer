"""Named physical requests, shared controls and hidden noise."""

import math
import unittest
from fractions import Fraction as Q
from itertools import product

from hksop.tools import run


def spot():
    return run("example", {"name": "spot"})["request"]


def noisy():
    request = spot()
    doc = request["document"]
    doc["factors"]["jitter"] = dict(role="noise", unit="urad", value=0, range=[-5, 10])
    doc["vectors"]["A"]["v"]["da"] = ["+", "@alpha", "@jitter"]
    return request


class Joint(unittest.TestCase):
    def test_named_rows_and_corner_witnesses(self):
        q = spot()
        result = run("joint", q)
        self.assertEqual(result["fields"]["B.dx"]["gains"], {"alpha": Q(1, 5)})
        self.assertEqual(result["fields"]["B.dh"]["offset"], -40)
        self.assertEqual(len(result["policy"]), 4)
        for p in result["policy"]:
            for k, value in p["controls"].items():
                q["document"]["factors"][k]["value"] = value
            actual = run("trace", {"document": q["document"]})["outputs"]["B"]
            for k in ("dx", "dh"):
                self.assertEqual(p["request"]["B." + k], actual[k])
                self.assertEqual(p["locked"]["B." + k], [actual[k]] * 2)

    def test_center_with_direction_remaining(self):
        q = spot()
        self.assertEqual(run("trace", {"document": q["document"]})["outputs"]["B"]["dx"], 200)
        q["requests"] = {"B.dx": [0, 0], "B.dh": [0, 0]}
        self.assertEqual(run("joint", q)["policy"][0]["controls"], {"alpha": -500, "beta": 200})
        q["requests"]["B.da"] = [0, 0]
        self.assertEqual(run("joint", q)["state"], "fail")

    def test_marginals_can_lie(self):
        q = spot()
        q["document"]["vectors"]["A"]["v"]["db"] = "@alpha"
        del q["document"]["factors"]["beta"]
        result = run("joint", q)
        self.assertEqual(result["state"], "fail")
        for key, value in q["requests"].items():
            self.assertEqual(result["fields"][key]["guaranteed_centers"], value)
        x, y = [result["counterexample"]["B." + s] for s in ("dx", "dh")]
        self.assertNotEqual(x - y, 140)

    def test_noise_is_hidden_after_setting(self):
        q = noisy()
        q["requests"] = {"B.dx": [0, 0]}
        self.assertEqual(run("joint", q)["state"], "fail")
        q["tolerances"] = {"B.dx": 1.5}
        result = run("joint", q)
        self.assertEqual(result["state"], "pass")
        self.assertEqual(result["policy"][0]["controls"]["alpha"], Q(-1005, 2))
        self.assertEqual(result["fields"]["B.dx"]["guaranteed_centers"], [-99.5, 300.5])
        self.assertEqual(result["policy"][0]["locked"]["B.dx"], [-1.5, 1.5])

    def test_nominal_target_and_locked_accept_differ(self):
        q = noisy()
        q["requests"] = {"B.dh": [0, 0]}
        row = {"use": "target", "lhs": "B.dx", "cmp": "==", "rhs": 0}
        q["document"]["constraints"] = [row]
        self.assertEqual(run("joint", q)["state"], "pass")
        row["use"] = "accept"
        self.assertEqual(run("joint", q)["state"], "fail")
        row["tol"] = Q(3, 2)
        self.assertEqual(run("joint", q)["state"], "pass")
        row["use"] = "window"
        self.assertEqual(run("joint", q)["state"], "unknown")

    def test_common_disturbance_cancels_before_projection(self):
        q = noisy()
        q["document"]["vectors"]["A"]["v"]["db"] = ["+", "@beta", "@jitter"]
        q["document"]["constraints"] = [
            {"use": "accept", "lhs": ["-", "B.dx", "B.dh"], "cmp": "==", "rhs": 140}
        ]
        q["requests"] = {"A.da": [0, 0]}
        q["tolerances"] = {"A.da": 10}
        result = run("joint", q)
        self.assertEqual(result["state"], "pass")
        u = result["policy"][0]["controls"]
        self.assertEqual(u["alpha"], u["beta"])

    def test_full_local_rank_is_insufficient(self):
        q = spot()
        q["document"]["constraints"] = [
            {"use": "domain", "lhs": ["+", "B.dx", "B.dh"], "cmp": "<=", "rhs": 200}
        ]
        result = run("joint", q)
        self.assertEqual(result["state"], "fail")
        self.assertEqual(result["counterexample"], {"B.dx": 300, "B.dh": 160})
        q["requests"]["B.dx"] = [-100, 40]
        self.assertEqual(run("joint", q)["state"], "pass")

    def test_nonphysical_stokes_vector_is_not_certified(self):
        q = spot()
        q["document"]["vectors"]["A"]["v"]["s1"] = 100
        self.assertEqual(run("joint", q)["state"], "unknown")

    def test_unknowns_and_malformed_inputs(self):
        q = spot()
        self.assertEqual(run("joint", dict(q, budget=2))["state"], "unknown")
        q["document"]["factors"]["beta"]["range"] = None
        self.assertEqual(run("joint", q)["state"], "unknown")
        for invalid in (
            {"requests": {}},
            {"requests": {"B.dx": [2, 1]}},
            {"requests": {"A.bad": [1, 1]}},
            {"tolerances": {"B.dx": -1}},
            {"tolerances": {"B.db": 0}},
            {"budget": 0},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                run("joint", dict(spot(), **invalid))

    def test_fixed_graph_controls_and_degenerate_boxes(self):
        q = spot()
        for f in q["document"]["factors"].values():
            f.update(role="fixed")
            del f["range"]
        q["requests"] = {"B.dx": [200, 200], "B.dh": [0, 0]}
        result = run("joint", q)
        self.assertEqual(result["state"], "pass")
        self.assertEqual(result["policy"][0]["controls"], {})
        q["requests"]["B.dx"] = [199, 200]
        self.assertEqual(run("joint", q)["state"], "fail")

    def test_interpolated_solution_replays(self):
        q = spot()
        q["document"]["vectors"]["A"]["v"]["db"] = ["+", "@alpha", "@beta"]
        q["requests"] = {"B.dx": [0, 200], "B.dh": [-120, 40]}
        result = run("joint", q)
        self.assertEqual(result["state"], "pass")
        for a, b in product([Q(0), Q(1, 3), Q(7, 11), Q(1)], repeat=2):
            rates = {"B.dx": a, "B.dh": b}
            u = {"alpha": 0, "beta": 0}
            for row in result["policy"]:
                weight = math.prod(
                    rates[k] if t == q["requests"][k][1] else 1 - rates[k]
                    for k, t in row["request"].items()
                )
                for k in u:
                    u[k] += row["controls"][k] * weight
            for k, value in u.items():
                q["document"]["factors"][k]["value"] = value
            out = run("trace", {"document": q["document"]})["outputs"]["B"]
            self.assertEqual((out["dx"], out["dh"]), (200 * a, -120 + 160 * b))

    def test_power_trace_and_nonlinear_boundary(self):
        doc = run("example", {"name": "polarizer"})["request"]["document"]
        # The exact 30/60 target in this document prevents a free 0..90 sweep.
        self.assertEqual(
            run("joint", {"document": doc, "requests": {"R.power": [0, 90]}})["state"], "fail"
        )
        doc["factors"]["theta"]["range"] = [0, 22.5]
        self.assertEqual(
            run("joint", {"document": doc, "requests": {"R.power": [0, 90]}})["state"], "unknown"
        )
        doc["factors"]["theta"]["range"] = [0, 45]
        for target in (0, 1, 15, 30, 45, 75, 89, 90):
            doc["factors"]["theta"]["value"] = math.degrees(math.asin(math.sqrt(target / 90))) / 2
            out = run("trace", {"document": doc})
            self.assertAlmostEqual(out["outputs"]["R"]["power"], target)
            self.assertAlmostEqual(out["outputs"]["T"]["power"], 90 - target)
            self.assertAlmostEqual(out["vectors"]["H"]["s1"], 90 - 2 * target)
