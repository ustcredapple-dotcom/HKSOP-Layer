"""Test the actual folding construction without shipping the supplier CAD."""

import math
import unittest
from copy import deepcopy

from hksop.library import kits
from hksop.realization import scene
from hksop.tools import decode, encode, run


class VerticalFold(unittest.TestCase):
    def test_wall_mount_and_downward_path(self):
        f = run("kit_map", dict(sku="VB6-F45"))
        row = f["record"]
        self.assertEqual(row["incident"], [1, 0, 0])
        self.assertEqual(row["directions"], {"R": [0, 0, -1]})
        self.assertEqual(row["datum_mm"], [100, 75, 112.5])
        self.assertEqual(
            row["wall_holes_xz_mm"], [[x, z] for x in (87.5, 112.5) for z in (100, 125)]
        )
        holes = []
        for x in (25, 175):
            q = run("support_map", dict(sku="VB6-R4", values=dict(offset_mm=[x, 12.5, 0])))
            holes.extend(pt[:2] for pt in q["placement"]["faces"]["base"]["selected_mm"])
        self.assertEqual(sorted(holes), sorted(row["holes_mm"]))
        data = dict(
            opticalDatumVerified=True,
            opticalCenterMm=dict(xMm=100, yMm=75),
            opticalAxisHeightMm=112.5,
            mountingHoleOffsetsMm=[dict(xMm=x, yMm=y, boreDiameterMm=6.4) for x, y in holes],
        )
        rec = dict(
            name="Fold",
            model="VB6-F45",
            revision=row["revision"],
            type="kit",
            kind="mirror",
            status="review",
            geometry=dict(placementAllowed=True),
            interfaces=data,
            limitations=[],
            bom=[],
            physics=dict(kit_map="VB6-F45", candidate_operations=["bench_kit"]),
            assets=[dict(role="step", sha256=row["step_sha256"])],
        )
        d = f["request"]["document"]
        d["vectors"].update(start={"v": d["vectors"]["I"].pop("v")}, end={})
        for k, frm, to, length in [("arrive", "start", "I", 90), ("down", "R", "end", 50)]:
            d["maps"][k] = {
                "op": "bench_space",
                "in": [frm],
                "out": [to],
                "params": dict(fields=["dx", "da", "dh", "db"], length=length),
            }
        d["root"] = "path"
        d["maps"]["path"] = {
            "op": "group",
            "in": ["start"],
            "out": ["end"],
            "children": ["arrive", "K", "down"],
        }
        self.assertTrue(run("trace", {"document": d})["inside_domain_and_windows"])
        spec = dict(
            board=dict(
                size_mm=[200, 200, 12.5], pitch_mm=25, origin_mm=[12.5, 12.5], hole_diameter_mm=6
            ),
            ports=dict(
                start=dict(point_mm=[10, 175, 112.5], dir=[1, 0, 0]),
                end=dict(point_mm=[100, 175, 62.5], dir=[0, 0, -1]),
            ),
            stations=dict(station=dict(record="VB6-F45", anchor_mm=[0, 100])),
            beam_radius_mm=0.5,
        )
        spec, rec = decode(encode([spec, rec]))
        result = scene.resolve(d, spec, {"VB6-F45": rec})
        self.assertLess(math.dist(result["beams"][1]["end_mm"], [100, 175, 62.5]), 1e-8)
        self.assertEqual(len(result["stations"][0]["holes_mm"]), 8)
        bad = deepcopy(rec)
        bad["interfaces"]["mountingHoleOffsetsMm"].pop()
        with self.assertRaisesRegex(ValueError, "mounting pattern"):
            scene.resolve(d, spec, {"VB6-F45": bad})
        with self.assertRaises(ValueError):
            kits.get("VB6-R3")
