"""Continuous structure synthesis and independent checks of its certificates."""

import itertools
import math
import random
import unittest
from fractions import Fraction as Q

from hksop.engine import alignment, linear
from hksop.tools import decode, encode, run


def request(x=200, a=500, eta=Q(85, 100)):
    q = run("example", {"name": "coupling"})["request"]
    q["alignment"].update(input_half_widths=dict(dx=x, dh=x, da=a, db=a), min_overlap=eta)
    return q


def stage(dx=220, da=650):
    return dict(id="Shift", op="local_offset", dx_um=dx, dh_um=dx, da_urad=da, db_urad=da)


def exact_polygon(columns, target):
    """Independent check via linear feasibility and every edge of the actuator cube."""
    n = len(columns)
    constraints = []
    for i in range(n):
        e = tuple(int(i == j) for j in range(n))
        constraints.extend([(e, 1), (tuple(-k for k in e), 1)])
    for axis in range(2):
        col = tuple(u[axis] for u in columns)
        constraints.extend([(col, target[axis]), (tuple(-k for k in col), -target[axis])])
    if linear.feasible(n, constraints) is not None:
        return 0
    best = sum(v * v for v in target)
    for j, axis in enumerate(columns):
        for signs in itertools.product(*[(0,) if k == j else (-1, 1) for k in range(n)]):
            off = [target[k] - sum(b * col[k] for col, b in zip(columns, signs)) for k in range(2)]
            along = Q(sum(a * b for a, b in zip(off, axis)), sum(a * a for a in axis))
            clip = max(-1, min(1, along))
            best = min(best, sum((b - a * clip) ** 2 for a, b in zip(axis, off)))
    return best


class Alignment(unittest.TestCase):
    def test_many_answers_from_same_library(self):
        for x, a, amount, end in [(20, 20, 0, None), (20, 500, 1, 20), (200, 500, 2, 100.78)]:
            with self.subTest(x=x, a=a):
                q = request(x, a)
                r = run("align", q)
                self.assertEqual((r["state"], r["minimum_count"]), ("pass", amount))
                self.assertEqual(len(r["elements"]), amount)
                self.assertFalse(r["manufacturing_released"])
                if amount:
                    self.assertAlmostEqual(float(r["elements"][-1]["z_mm"]), end)
                self.assertEqual(len(r["excluded"]), amount)
                self.assertEqual(r["span"]["state"], "pass")
                self.assertGreaterEqual(r["worst_overlap_approx"], 0.85)

    def test_tighter_overlap_changes_placement(self):
        for target, end in [(Q(85, 100), Q(10078, 100)), (Q(9, 10), Q(11252, 100)), (1, 160)]:
            q = request(eta=target)
            r = run("align", q)
            self.assertEqual([p["z_mm"] for p in r["elements"]], [20, end])
            self.assertEqual(r["span"]["lower_mm"], end - 20 - Q(1, 100))
            self.assertEqual(r["span"]["upper_mm"], end - 20)
            self.assertEqual(r["dominated_by"], {"Mx": "Mxy", "My": "Mxy"})
            self.assertEqual(r["aperture_state"], "unknown")
            s, parts = alignment.parse(q)
            self.assertTrue(
                s.ruled_out(alignment.span_bound(s, [parts[-1]] * 2, end - 20 - Q(1, 100)))
            )
            self.assertTrue(s.meets(r["cost_upper"]))
            if target == 1:
                self.assertTrue(all(not any(v["output"].values()) for v in r["policy"]))

    def test_native_control_and_vertex_replay(self):
        r = decode(encode(run("align", request())))
        self.assertEqual(r["replayed_corners"], 16)
        doc = r["request"]["document"]
        self.assertEqual(set(doc["factors"]), {"turn1", "turn2", "tilt1", "tilt2"})
        self.assertEqual(doc["maps"]["Drift2"]["params"]["length"], Q(8078, 100))
        eff = []
        for corner in r["policy"]:
            doc["vectors"]["Source"]["v"] = corner["input"]
            for k, value in corner["controls"].items():
                self.assertLessEqual(abs(value), 1000)
                doc["factors"][k]["value"] = value
            trace = run("trace", r["request"])
            v = trace["outputs"]["Receiver"]
            self.assertEqual(corner["output"], v)
            self.assertEqual(
                trace["vectors"]["After1"]["da"],
                corner["input"]["da"] + 2 * corner["controls"]["turn1"],
            )
            div = 399000 / (math.pi * 300)
            loss = sum(float(v[k] / 300) ** 2 for k in ["dx", "dh"]) + sum(
                float(v[k] / div) ** 2 for k in ["da", "db"]
            )
            eff.append(math.exp(-loss))
        self.assertAlmostEqual(min(eff), float(r["worst_overlap_approx"]), places=13)

    def test_no_xy_primitive_or_no_y_control(self):
        q = request()
        q["primitives"].pop()
        r = run("align", q)
        self.assertEqual(r["minimum_count"], 4)
        self.assertEqual([e["primitive"] for e in r["elements"]], ["Mx", "My", "Mx", "My"])
        self.assertEqual(r["span"]["state"], "pass")
        self.assertLessEqual(r["span"]["upper_mm"] - r["span"]["lower_mm"], Q(1, 100))
        q["primitives"].pop()
        q["alignment"]["min_gap_mm"] = 0
        self.assertEqual(run("align", q)["state"], "fail")

    def test_actuator_travel_can_force_three(self):
        q = request()
        q["primitives"] = [dict(id="Small", op="bench_mirror", turn_urad=260, tilt_urad=260)]
        r = run("align", q)
        self.assertEqual(r["minimum_count"], 3)
        self.assertEqual(r["span"]["state"], "pass")
        q["alignment"]["min_gap_mm"] = 140
        self.assertEqual(run("align", q)["state"], "fail")

    def test_new_primitive_can_replace_mirrors(self):
        q = request(eta=1)
        q["primitives"].append(stage())
        r = run("align", q)
        self.assertEqual([p["primitive"] for p in r["elements"]], ["Shift"])
        self.assertEqual(r["worst_overlap_approx"], 1)
        q["primitives"] = [stage(210, 0), q["primitives"][2]]
        r = run("align", q)
        self.assertEqual(r["minimum_count"], 2)
        self.assertEqual([p["primitive"] for p in r["elements"]], ["Mxy", "Shift"])
        self.assertEqual(r["span"]["upper_mm"], 5)
        self.assertEqual(r["worst_overlap_approx"], 1)

    def test_locked_quantifier(self):
        q = request()
        q["alignment"]["observation"] = "locked"
        r = run("align", q)
        self.assertEqual(r["state"], "fail")
        self.assertIn("symmetric", r["reason"])
        q = request(20, 20)
        q["alignment"]["observation"] = "locked"
        self.assertEqual(run("align", q)["minimum_count"], 0)

    def test_budget_does_not_claim_impossibility_or_optimality(self):
        q = request()
        self.assertEqual(run("align", dict(q, budget=1))["state"], "unknown")
        q["primitives"].pop()
        r = run("align", dict(q, budget=100))
        self.assertEqual(r["state"], "pass")
        self.assertEqual(r["span"]["state"], "unknown")
        self.assertEqual(r["minimum_count"], 4)
        self.assertEqual(r["replayed_corners"], 16)

    def test_gaps_empty_sets_and_singletons(self):
        q = request()
        q["alignment"]["min_gap_mm"] = 300
        self.assertEqual(run("align", q)["state"], "fail")
        q["alignment"].update(min_gap_mm=0, clearance_mm=150)
        self.assertEqual(run("align", q)["state"], "fail")
        self.assertEqual(run("align", dict(q, primitives=[]))["state"], "fail")
        q = request(0, 0, 1)
        q.update(values={"dx": 0, "da": 0, "dh": 0, "db": 0}, primitives=[])
        r = run("align", q)
        self.assertEqual((r["minimum_count"], r["replayed_corners"]), (0, 1))
        self.assertEqual(r["setting"]["controls"], {})

    def test_policy_is_available_at_a_measured_interior_point(self):
        q = request()
        q["values"] = dict(dx=34, dh=-6, da=245, db=56)
        r = run("align", q)
        data = r["setting"]
        self.assertEqual(data["input"], q["values"])
        self.assertGreaterEqual(data["overlap_approx"], r["worst_overlap_approx"])
        self.assertEqual(run("trace", data["request"])["outputs"]["Receiver"], data["output"])
        self.assertEqual(r["elements"], run("align", request())["elements"])
        q["values"].update(da=501)
        with self.assertRaises(ValueError):
            run("align", q)

    def test_joint_uses_same_policy_on_an_interior_request(self):
        q = run("example", {"name": "spot"})["request"]
        q["values"] = {"B.dx": -25, "B.dh": 75}
        r = run("joint", q)
        self.assertEqual(r["setting"]["controls"], {"alpha": -625, "beta": 575})
        q["values"].pop("B.dx")
        with self.assertRaises(ValueError):
            run("joint", q)

    def test_invalid_statuses_and_unknown_models(self):
        for changes in (
            {"min_overlap": 0},
            {"min_overlap": 1.1},
            {"clearance_mm": 151},
            {"span_tolerance_mm": 0},
            {"observation": "guess"},
            {"z_mm": [2, 4]},
            {"count": 2},
            {"waist_um": False},
            {"min_gap_mm": -5},
        ):
            q = request()
            q["alignment"].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                run("align", q)
        q = request()
        q["primitives"][0]["op"] = "powered_lens"
        self.assertEqual(run("align", q)["state"], "unknown")
        q = request()
        q["primitives"][0]["turn_urad"] = -2
        with self.assertRaises(ValueError):
            run("align", q)
        q = request()
        q["primitives"].append(q["primitives"][1])
        with self.assertRaises(ValueError):
            run("align", q)

    def test_polygon_projection_against_independent_solver(self):
        rng = random.Random(82)
        for n in range(5):
            for _ in range(16):
                columns = sorted(
                    [(Q(rng.randint(0, 6)), Q(rng.randint(1, 4))) for _ in range(n)],
                    key=lambda a: -a[0] / a[1],
                )
                if rng.randint(0, 1):
                    columns.insert(0, (Q(3), Q(0)))
                target = (Q(rng.randint(-15, 15)), Q(rng.randint(-13, 13)))
                cost, weights = alignment._closest(columns, target)
                self.assertEqual(cost, exact_polygon(columns, target))
                self.assertTrue(all(-1 <= w <= 1 for w in weights))
                replay = tuple(sum(w * c[i] for w, c in zip(weights, columns)) for i in (0, 1))
                self.assertEqual(cost, sum((v - t) ** 2 for v, t in zip(replay, target)))

    def test_global_bounds_and_relaxation_against_feasible_points(self):
        rng = random.Random(9213)
        q = request()
        q["primitives"].append(stage(33, 300))
        s, parts = alignment.parse(q)
        for n in range(1, 6):
            for _ in range(7):
                positions = tuple(
                    Q(20 + i * 5 + j) for i, j in enumerate(sorted(rng.sample(range(230), n)))
                )
                word = tuple(rng.choice(parts) for _ in range(n))
                lo = tuple(max(s.near, p - 12) for p in positions)
                hi = tuple(min(s.far, p + 22) for p in positions)
                actual, _ = alignment.score(s, word, positions, positions)
                relaxed, _ = alignment.score(s, word, lo, hi)
                support = alignment.span_bound(s, word, positions[-1] - positions[0])
                self.assertLessEqual(support, actual)
                self.assertLessEqual(relaxed, actual)

    def test_overlap_decision_is_conservative(self):
        for eta in [Q(1), Q(1, 2), Q(1, 10**150), 1 - Q(1, 10**60)]:
            s, _ = alignment.parse(request(eta=eta))
            lo, hi = s.threshold
            self.assertLessEqual(lo, hi)
            self.assertTrue(s.meets(lo))
            self.assertFalse(s.ruled_out(lo))
            self.assertTrue(s.ruled_out(hi + 1))
        q = request()
        s, _ = alignment.parse(q)
        self.assertAlmostEqual(float(s.threshold[0]), -math.log(0.85))
