"""Entrance-stop checks for exact affine reachability and robust acceptance."""

import unittest
from fractions import Fraction as Q

from hksop.tools import run


def mirror(*, dx="@x", span=1000, value=0, target=None):
    beam = {"lambda": 399, "dx": dx, "da": 0}
    params = dict(fields=list(beam), aperture=dict(radius_mm=1, incidence_deg=0, clear_mm=4))
    doc = {
        "format": "HKSOP/0.7",
        "id": "Stop",
        "mode": "candidate",
        "root": "M",
        "vectors": {"I": {"v": beam}, "O": {}},
        "maps": {"M": {"op": "bench_mirror", "in": ["I"], "out": ["O"], "params": params}},
        "factors": {"x": dict(role="noise", unit="um", value=value, range=[-span, span])},
        "constraints": [dict(use="accept", lhs="O.dx", cmp="==", rhs=0, tol=1000)],
    }
    if target is not None:
        beam["dx"] = ["+", "@u", "@x"]
        doc["factors"]["u"] = dict(role="control", unit="um", value=dx, range=[-1000, 1000])
        doc["constraints"].append(dict(use="target", lhs="O.dx", cmp="==", rhs=target))
    return {"document": doc}


class ApertureSolver(unittest.TestCase):
    def test_current_clipping_without_target(self):
        request = mirror(value=1000)
        self.assertEqual(run("trace", request)["apertures"]["M"]["margin_mm"], -0.5)
        for action in ("solve", "diagnose"):
            result = run(action, request)
            self.assertEqual(result["targets"], "not_requested")
            self.assertEqual(result["nominal_domain"], "fail")
            self.assertNotEqual(result["locked_domain"], "pass")
            self.assertNotEqual(result["accept"][0]["state"], "pass")
            self.assertIn("aperture", result["physical_issue"])
        self.assertEqual(result["robust"]["state"], "fail")

    def test_strict_noise_limit(self):
        for span, expected in ((499, "pass"), (500, "unknown"), (1000, "unknown")):
            with self.subTest(span=span):
                request = mirror(span=span)
                self.assertEqual(run("trace", request)["aperture_state"], "pass")
                self.assertEqual(run("solve", request)["locked_domain"], expected)
                result = run("diagnose", request)
                self.assertEqual(result["nominal_domain"], "pass")
                self.assertEqual(result["accept"][0]["state"], expected)
                self.assertEqual(result["robust"]["state"], expected)

    def test_offsets_and_loss_limit_are_retained(self):
        request = mirror(span=100)
        stop = request["document"]["maps"]["M"]["params"]["aperture"]
        stop.update(offset_mm=Q(1, 10), max_loss=Q(1, 1000))
        self.assertEqual(run("trace", request)["aperture_state"], "pass")
        self.assertEqual(run("diagnose", request)["robust"]["state"], "unknown")

    def test_two_axis_decenter(self):
        request = mirror(span=400)
        doc = request["document"]
        doc["vectors"]["I"]["v"].update(dh="@x", db=0)
        doc["maps"]["M"]["params"]["fields"] += ["dh", "db"]
        self.assertEqual(run("diagnose", request)["robust"]["state"], "unknown")

    def test_q_enlargement_can_exceed_declared_radius(self):
        request = mirror(dx=0)
        doc = request["document"]
        doc["vectors"]["I"]["v"].update(qRe="@x", qIm=100)
        params = doc["maps"]["M"]["params"]
        params["fields"] += ["qRe", "qIm"]
        params["aperture"].update(radius_mm=Q(1, 10), clear_mm=Q(2, 5))
        doc["factors"]["x"].update(unit="mm", range=[-100, 100])
        self.assertEqual(run("trace", request)["aperture_state"], "pass")
        self.assertEqual(run("diagnose", request)["robust"]["state"], "unknown")
        params["aperture"]["clear_mm"] = Q(1, 2)
        self.assertEqual(run("diagnose", request)["robust"]["state"], "pass")

    def test_target_requires_distinct_noise_check(self):
        result = run("diagnose", mirror(dx=0, target=450, span=100))
        self.assertEqual(result["locked_domain"], "pass")
        self.assertEqual(result["targets"], "pass")
        self.assertEqual(result["at_witness"]["locked_domain"], "unknown")
        self.assertEqual(result["robust"]["state"], "unknown")

    def test_repaired_target_can_pass(self):
        result = run("diagnose", mirror(dx=850, target=0, span=100))
        self.assertNotEqual(result["locked_domain"], "pass")
        self.assertEqual(result["nominal_domain"], "pass")
        self.assertEqual(result["robust"]["state"], "pass")
        self.assertEqual(result["robust"]["witness"], {"u": 0})

    def test_only_clipped_settings_in_control_window(self):
        request = mirror()
        doc = request["document"]
        doc["factors"]["x"]["role"] = "control"
        doc["constraints"].append(dict(use="domain", lhs="O.dx", cmp=">=", rhs=600))
        self.assertEqual(run("solve", request)["nominal_domain"], "unknown")
        doc["constraints"][-1].update(cmp="==", rhs=200)
        self.assertEqual(run("solve", request)["nominal_domain"], "pass")

    def test_missing_spot_preserves_math(self):
        request = mirror(value=1000)
        del request["document"]["maps"]["M"]["params"]["aperture"]["radius_mm"]
        result = run("diagnose", request)
        self.assertEqual(result["point"]["aperture_state"], "unknown")
        self.assertEqual(result["robust"]["state"], "pass")

    def test_angle_noise_alone_does_not_move_entrance_spot(self):
        request = mirror(dx=0)
        request["document"]["vectors"]["I"]["v"]["da"] = "@x"
        request["document"]["factors"]["x"]["unit"] = "urad"
        self.assertEqual(run("diagnose", request)["robust"]["state"], "pass")
