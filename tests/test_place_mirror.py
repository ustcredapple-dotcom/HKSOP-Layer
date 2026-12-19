"""Exercise the public service with a synthetic post-mounted stage."""

import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from hksop import services
from hksop.storage import library


def request(x=68, y=60, **limits):
    # Two 3:4:5 triangles. No placement or slide settings in the request.
    return dict(
        Vin=dict(p_mm=[x - 15, y + 20, 32], dir=[0.6, -0.8, 0]),
        Vout=dict(p_mm=[x + 15, y + 20, 32], dir=[0.6, 0.8, 0]),
        C=dict(board_mm=[140, 140, 8], pitch_mm=10, edge_to_first_hole_mm=10, **limits),
    )


class PlaceMirror(unittest.TestCase):
    def setUp(self):
        self.spec = dict(
            axis="translation",
            mount="post",
            mode="continuous",
            range=[0, 6],
            live=False,
            hold=False,
            bases=["P"],
            top="T",
            stack_mm=10,
        )
        self.row = dict(
            id="stage",
            name="stage",
            revision="1",
            status="review",
            bom=[],
            interfaces=dict(motion=self.spec),
            limitations=[],
        )
        self.index = {"stage": self.row}
        self.grid = dict(
            pitch_mm=10,
            positive_mm=[0, 6],
            negative_from_next_mm=[4, 10],
            reversible=True,
            evidence_sha256="a" * 64,
            orientation_sha256="b" * 64,
        )
        self.root = self.enterContext(patch.object(library, "attached", return_value=Path("fake")))
        self.enterContext(patch.object(library, "read", return_value=("fixture", self.index, {})))
        self.evidence = self.enterContext(
            patch.object(library, "grid_evidence", return_value=self.grid)
        )

    def call(self, r, state="candidate"):
        before = deepcopy(r)
        result = services.dispatch("place_mirror", r)
        self.assertEqual(before, r)
        self.assertFalse(result["manufacturing_released"])
        self.assertEqual(result["state"], state, result)
        self.assertEqual(result["selected"] is None, state != "candidate")
        return result

    def test_search_and_sign(self):
        r = self.call(request())
        self.assertEqual(r["trials"][0]["reading_mm"], 8)
        self.assertIn("Target outside motion range", r["trials"][0]["reasons"])
        p = r["selected"]
        self.assertEqual(p["anchor_mm"], [70, 60])
        self.assertEqual(p["holes_mm"], [[60, 50], [60, 70], [80, 50], [80, 70]])
        self.assertEqual(p["base_yaw_deg"], 180)
        self.assertEqual(p["carrier_yaw_deg"], 0)
        self.assertEqual(p["reading_mm"], 2)
        self.assertEqual(p["remaining_mm"], 4)
        self.assertEqual(p["displacement_mm"], [-2, 0])
        self.assertEqual(r["optics"]["normal"], [0, 1, 0])

    def test_rank_with_overlap_and_exact_endpoints(self):
        for x, possible, orientation, reading in (
            (60, 1, "forward", 0),
            (64, 2, "forward", 4),
            (65, 2, "forward", 5),
            (66, 2, "reverse", 4),
            (66.0001, 1, "reverse", 3.9999),
            (70, 1, "forward", 0),
        ):
            with self.subTest(x=x):
                result = self.call(request(x))
                self.assertEqual(sum(p["state"] == "candidate" for p in result["trials"]), possible)
                p = result["selected"]
                self.assertEqual((p["orientation"], p["reading_mm"]), (orientation, reading))
        self.assertEqual(self.call(request(66, allow_reverse=False))["selected"]["reading_mm"], 6)

    def test_all_four_world_axes(self):
        r = request()
        for k, (a, d) in enumerate(
            [([70, 60], [-2, 0]), ([80, 70], [0, -2]), ([70, 80], [2, 0]), ([60, 70], [0, 2])]
        ):
            p = self.call(r)["selected"]
            self.assertEqual(p["anchor_mm"], a)
            self.assertEqual(p["displacement_mm"], d)
            self.assertEqual(p["base_yaw_deg"], (k * 90 + 180) % 360)
            self.assertEqual(p["carrier_yaw_deg"], k * 90)
            for port in [r["Vin"], r["Vout"]]:
                x, y, z = port["p_mm"]
                u, v, w = port["dir"]
                port.update(p_mm=[140 - y, x, z], dir=[-v, u, w])

    def test_explicit_locks(self):
        for opts in (
            dict(allow_reverse=False),
            dict(allow_reindex=False),
            dict(allowed_base_yaw_deg=[0, 90]),
            dict(translational_axis="+X"),
            dict(translational_axis="Y"),
            dict(translational_axis="+X only, no reversal or reindexing", allow_reverse=True),
        ):
            with self.subTest(opts=opts):
                self.call(request(**opts), "unknown")
        self.call(request(translational_axis="-X"))
        self.call(request(63, translational_axis="+X only, no reversal or reindexing"))

    def test_occupancy_on_either_site_and_fallback(self):
        for hole in [[50, 50], [60, 50]]:
            self.call(request(occupied_holes_mm=[hole]), "unknown")
        self.assertEqual(
            self.call(request(66, occupied_holes_mm=[[60, 50]]))["selected"]["orientation"],
            "forward",
        )
        self.call(request(occupied_holes_mm=[[90, 50]]))

    def test_limits(self):
        for opts in (
            dict(mount="side"),
            dict(thread="M4"),
            dict(live=True),
            dict(accuracy=1),
            dict(top="Q"),
            dict(base="U"),
            dict(stack_mm=11),
            dict(mandatory_continuous_axes=["translation", "yaw"]),
            dict(min_body_edge_mm=50),
        ):
            with self.subTest(opts=opts):
                self.call(request(**opts), "unknown")
        self.call(request(top="T", base="P", stack_mm=10))
        self.call(request(y=61), "unknown")
        self.call(request(y=10), "unknown")
        self.call(request(y=20, min_body_edge_mm=3), "unknown")
        self.grid["pitch_mm"] = 20
        self.call(request(), "unknown")

    def test_missing_or_unverified_data(self):
        self.grid["reversible"] = False
        self.call(request(), "unknown")
        self.call(request(63))
        self.evidence.return_value = None
        self.call(request(63), "unknown")
        self.root.return_value = None
        self.call(request(), "unconfigured")

    def test_blocked_dependency_and_hold(self):
        self.spec["hold"] = True
        self.call(request(), "unknown")
        self.spec["hold"] = False
        self.row["status"] = "reference"
        self.call(request(), "unknown")
        self.row["status"] = "review"
        self.index["child"] = dict(status="blocked", interfaces={}, bom=[])
        self.row["bom"] = [dict(id="child", quantity=1)]
        self.call(request(), "unknown")
        self.evidence.assert_not_called()

    def test_malformed_constraints(self):
        for opts in (
            dict(allow_reverse="false"),
            dict(occupied_holes_mm=[[10]]),
            dict(translational_axis="not specified"),
            dict(allow_revers=True),
        ):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                services.dispatch("place_mirror", request(**opts))

    def test_unreachable_optics_skip_storage(self):
        r = request()
        r["Vout"]["dir"] = r["Vin"]["dir"]
        self.call(r, "unknown")
        self.root.assert_not_called()
