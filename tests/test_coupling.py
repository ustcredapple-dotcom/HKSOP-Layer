"""Adversarial examples for independent, simultaneous alignment of fiber heads."""

import unittest
from copy import deepcopy
from fractions import Fraction as Q
from pathlib import Path

from hksop.design.layout import svg
from hksop.tools import decode, run


def example(name="reference-and-branches"):
    return decode((Path(__file__).parents[1] / "docs/examples" / (name + ".json")).read_text())


def check(request):
    return run("coupling_audit", request)


class FiberAlignment(unittest.TestCase):
    def test_one_pair_cannot_be_assigned_to_three_heads(self):
        case = example("shared-pair")
        before = deepcopy(case)
        r = check(case)
        self.assertEqual(before, case)
        self.assertEqual(r["state"], "fail")
        self.assertEqual((r["spatial"]["rank"], r["spatial"]["required_rank"]), (4, 12))
        self.assertEqual(r["coverage"]["state"], "fail")
        self.assertEqual([h["rank"] for h in r["heads"].values()], [4, 4, 4])
        self.assertTrue(all(h["while_others_held"] == 0 for h in r["heads"].values()))
        self.assertEqual(sum(h["assignment"] == "reference" for h in r["heads"].values()), 1)
        self.assertIn("reused_mirror", {i["code"] for i in r["issues"]})
        self.assertIn("P.T", r["heads"]["B"]["barriers"])
        self.assertIn("P.R", r["heads"]["A"]["barriers"])
        self.assertIn("Q.R", r["heads"]["C"]["barriers"])
        self.assertFalse(r["manufacturing_released"])

    def test_gate_cannot_be_bypassed_by_requesting_only_power(self):
        doc = example("shared-pair")["document"]
        doc["constraints"] = [dict(lhs="A.power", cmp=">=", rhs=1, use="target")]
        self.assertEqual(run("trace", dict(document=doc))["coupling"]["state"], "fail")
        d = run("diagnose", dict(document=doc, targets=["A.power"]))
        self.assertEqual(d["coupling"]["structure"], "fail")
        result = run("search", dict(document=doc, rules={}))
        self.assertNotEqual(result["state"], "pass")
        self.assertIsNone(result["selected"])
        self.assertEqual(result["tried"][-1]["coupling"]["structure"], "fail")

    def test_same_head_errors_are_corrected_by_private_mirrors(self):
        base, fixed = example("shared-pair"), example("same-offsets")
        for site, offset in base["coupling"]["offsets"].items():
            self.assertEqual(fixed["coupling"]["offsets"][site], offset)
        self.assertEqual(base["coupling"]["tolerances"], fixed["coupling"]["tolerances"])
        r = check(fixed)
        self.assertEqual(r["state"], "pass")
        self.assertEqual(r["spatial"]["rank"], 12)
        cert = r["coverage"]
        values = {k: p[""] for k, p in cert["policy"].items()}
        self.assertEqual([values["xCommon1"], values["xCommon2"]], [50, -50])
        self.assertEqual([values["xPairB1"], values["xPairB2"]], [-100, 100])
        self.assertEqual([values["xPairC1"], values["xPairC2"]], [-50, 50])
        self.assertEqual(len(cert["residuals"]), 12)
        for row in cert["residuals"].values():
            self.assertEqual(sum(v * (values[k] if k else 1) for k, v in row.items()), 0)

    def test_coincident_targets_do_not_prove_independent_adjustability(self):
        req = example("shared-pair")
        for name in ("HeadA", "HeadB", "HeadC"):
            req["coupling"]["offsets"][name]["dx"] = 10
        r = check(req)
        self.assertEqual(r["coverage"]["state"], "pass")
        self.assertEqual(r["structure"], "fail")
        self.assertEqual(r["state"], "fail")

    def test_reference_and_private_corrections(self):
        r = check(example())
        self.assertEqual(r["state"], "pass")
        self.assertEqual(r["spatial"]["rank"], 12)
        self.assertEqual(r["heads"]["A"]["assignment"], "reference")
        self.assertEqual(r["heads"]["B"]["assignment"], "local")
        self.assertEqual(r["heads"]["C"]["assignment"], "local")
        self.assertEqual([h["while_others_held"] for h in r["heads"].values()], [4, 4, 4])
        self.assertEqual(r["coverage"]["margins"]["A.dx"], Q(1, 2))
        self.assertEqual(r["coverage"]["observed"].count("mountP"), 1)
        self.assertEqual(r["coverage"]["method"], "affine")
        self.assertFalse(r["manufacturing_released"])

    def test_installation_visibility_and_post_lock_noise(self):
        req = example()
        req["coupling"]["observed"].remove("HeadB_dx")
        self.assertEqual(check(req)["coverage"]["state"], "fail")
        req = example()
        req["document"]["factors"]["lockA"]["range"] = [-2, 2]
        self.assertEqual(check(req)["coverage"]["row"], "A.dx")
        req["coupling"]["observed"].append("lockA")
        with self.assertRaises(ValueError):
            check(req)

    def test_missing_is_not_zero(self):
        for key in ("H", "Q.T", "Q.R", "P.T", "P.R", "HeadC", "Common1"):
            req = example()
            del req["coupling"]["offsets"][key]
            r = check(req)
            self.assertEqual((r["structure"], r["state"]), ("pass", "unknown"))
            self.assertIn(key, r["missing"]["offsets"])
        req = example()
        req["document"]["factors"]["HeadA_dx"]["range"] = None
        self.assertEqual(check(req)["state"], "unknown")

    def test_rejection_after_an_extra_reflection_or_large_transmission(self):
        for op, params in [("bench_mirror", {}), ("bench_isolator", dict(eta=1))]:
            req = example()
            node = req["document"]["maps"]["LastC"]
            node.update(op=op, params=dict(params, fields=node["params"]["fields"]))
            self.assertIn("LastC", check(req)["heads"]["C"]["barriers"])
            self.assertEqual(check(req)["state"], "fail")

    def test_thin_plate_must_have_a_budget(self):
        req = example()
        node = req["document"]["maps"]["LastC"]
        node.update(op="bench_hwp", params=dict(axis=10, fields=node["params"]["fields"]))
        self.assertEqual(check(req)["state"], "unknown")
        req["coupling"]["offsets"]["LastC"] = dict(dx=1, dh=0, da=0, db=0)
        self.assertEqual(check(req)["state"], "pass")

    def test_alias_unlocked_and_coincident_mirrors(self):
        for mode in ("factor", "instance", "zero_length", "pinned"):
            req = example()
            d = req["document"]
            if mode == "factor":
                d["maps"]["PairC1"]["params"]["turn"] = ["@xPairB1"]
            elif mode == "instance":
                d["maps"]["PairC1"]["hardware"] = "PairB1"
            elif mode == "zero_length":
                d["maps"]["PairCSpan"]["params"]["length"] = 0
            else:
                d["factors"]["xPairC1"]["range"] = [0, 0]
            self.assertEqual(check(req)["state"], "fail", mode)

    def test_small_travel_does_not_follow_from_rank(self):
        req = example()
        for f in req["document"]["factors"].values():
            if f["role"] == "control":
                f["range"] = [-1, 1]
        r = check(req)
        self.assertEqual(r["spatial"]["rank"], 12)
        self.assertEqual(r["coverage"]["state"], "fail")

    def test_recursive_group_preserves_the_screen(self):
        req = example()
        maps = req["document"]["maps"]
        old = check(req)
        maps["SteerB"] = {
            "op": "group",
            "in": ["QT"],
            "out": ["PairB2Out"],
            "children": ["PairB1", "PairBSpan", "PairB2"],
        }
        children = maps["All"]["children"]
        names = maps["SteerB"]["children"]
        maps["All"]["children"] = [x for x in children if x not in names] + ["SteerB"]
        self.assertEqual(old, check(req))

    def test_default_keeps_mirrors_and_summary(self):
        req = run("example", dict(name="fiber"))["request"]
        r = run("propose", req)
        self.assertEqual(r["power_rank"], 3)
        self.assertEqual(r["coupling"]["spatial"]["rank"], 12)
        self.assertEqual(r["coupling"]["state"], "unknown")
        self.assertEqual(r["coupling"]["structure"], "pass")
        image = svg(r["design"]["views"]["layout"]["payload"])
        self.assertIn("M3a → M3b → F3", image)
        self.assertIn("Joint alignment · unknown", image)
        req["requirements"]["steering"] = False
        r = run("propose", req)
        self.assertEqual(r["nominal"], "pass")
        self.assertEqual(r["coupling"]["state"], "fail")
        self.assertNotEqual(r["state"], "pass")

    def test_eight_receivers_have_one_joint_32_row_problem(self):
        request = run("example", dict(name="fiber"))["request"]
        doc = request["document"]
        outputs = [f"Arm{i}" for i in range(1, 9)]
        doc["vectors"] = {"I": {"v": {"lambda": 399, "power": 500}}, **{k: {} for k in outputs}}
        doc["maps"]["F"]["out"] = outputs
        doc["constraints"] = [
            dict(use="target", lhs=k + ".power", cmp=">=", rhs=20) for k in outputs
        ]
        request["requirements"]["board_mm"] = [700, 1100]
        result = run("propose", request)
        self.assertEqual(result["power_rank"], 8)
        self.assertEqual(result["coupling"]["spatial"]["rank"], 32)
        self.assertTrue(
            all(h["while_others_held"] == 4 for h in result["coupling"]["heads"].values())
        )

    def test_dark_receiver_needs_an_illuminated_alignment_point(self):
        req = example()
        req["document"]["maps"]["HeadB"]["params"]["eta"] = 0
        r = check(req)
        self.assertEqual(r["coverage"]["state"], "pass")
        self.assertEqual(r["illumination"]["dark_or_unknown"], ["B"])
        self.assertEqual(r["state"], "unknown")

    def test_extra_control_window_is_not_discarded(self):
        req = example()
        req["document"]["constraints"] = [dict(use="window", lhs="@xCommon1", cmp="==", rhs=0)]
        self.assertEqual(check(req)["coverage"]["state"], "fail")
        req["document"]["constraints"][0]["lhs"] = ["+", "@xCommon1", "@xCommon2"]
        self.assertEqual(check(req)["coverage"]["state"], "unknown")
