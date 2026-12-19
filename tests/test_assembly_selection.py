"""Synthetic optical SKUs and assemblies, real OCC intersections and STEP round trip."""

import json
import os
import unittest
from fractions import Fraction
from hashlib import sha256
from importlib.resources import files
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from hksop.language import core
from hksop.library import catalog, records
from hksop.realization import pipeline


def make_step(root, radius, width):
    """Three mechanical bodies and one optical disk, in registration order."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    from hksop.cad import solids

    foot = solids.board(
        dict(size_mm=[width, 24, 5], origin_mm=[width / 2, 12], pitch_mm=12.5, hole_diameter_mm=6.4)
    )
    base = solids.transform(
        foot, [[1, 0, 0, -width / 2], [0, 1, 0, -12], [0, 0, 1, 5], [0, 0, 0, 1]]
    )
    stage = BRepPrimAPI_MakeBox(gp_Pnt(-6, 5, 5), 12, 6, 11).Shape()
    frame = BRepPrimAPI_MakeBox(
        gp_Pnt(-2, -radius - 3, 16), 4, 2 * radius + 6, 62.5 + radius + 3 - 16
    ).Shape()
    disk = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(-2, 0, 62.5), gp_Dir(1, 0, 0)), radius, 4).Shape()
    holder = BRepAlgoAPI_Cut(frame, disk).Shape()
    path = root / "fixture.step"
    solids.export({"kit": solids.compound([base, stage, holder, disk])}, path)
    digest = sha256(path.read_bytes()).hexdigest()
    asset = dict(role="step", extension="step", sha256=digest, bytes=path.stat().st_size)
    path.rename(root / "assets" / records.filename(asset))
    return asset


def install(root):
    (root / "assets").mkdir()
    table, rows = {}, []
    for n, clear, width in ((1, 22, 22), (2, 46, 32)):
        sku = f"TEST-{n}-INCH"
        diameter = Fraction(127 * n, 5)
        table[sku] = dict(
            sku=sku,
            kind="lens",
            brand="LBTEK",
            band_nm=[400, 700],
            focal_mm=100,
            diameter_mm=diameter,
            clear_mm=clear,
            source="synthetic",
        )

        def part(kind):
            key = f"{kind}-{n}"
            return dict(
                id=key,
                name=key,
                type="part",
                kind=kind,
                model=key,
                brand="Custom",
                status="review",
                source={"id": "synthetic"},
                revision="v1",
                geometry={},
                physics={},
                interfaces={},
                assets=[],
                bom=[],
                limitations=[],
                manufacturing={},
                manufacturing_released=False,
            )

        glass, holder, base, stage = map(part, ("lens", "mount", "base", "adjustment"))
        glass.update(brand="LBTEK", model=sku)
        stage["interfaces"]["motion"] = dict(
            axis="yaw",
            mode="continuous",
            range=[-2, 2],
            mount="post",
            live=False,
            hold=False,
            bases=[base["model"]],
            top=holder["model"],
        )
        members = [glass, holder, base, stage]
        step = make_step(root, float(diameter / 2), width)
        kit = part("kit")
        zero = dict(xMm=0, yMm=0)
        slot = dict(type="lens", replacesComponentId=glass["id"], diameterMm=diameter)
        kit.update(
            type="kit",
            kind="lens",
            assets=[step],
            geometry={"placementAllowed": True},
            bom=[dict(id=r["id"], quantity=1) for r in members],
            physics=dict(opticalSlots=[slot]),
            interfaces=dict(
                opticalDatumVerified=True,
                opticalAxisHeightMm=62.5,
                opticalSurfaceAngleDeg=90,
                opticalCenterMm=zero,
                mountingHoleOffsetsMm=[zero],
                opticalRegistration=dict(
                    step_sha256=step["sha256"], members=[3], clear_radius_mm=clear // 2
                ),
            ),
        )
        rows.extend([*members, kit])
    doc = dict(format=records.FORMAT, revision="synthetic", records=rows)
    (root / "library.json").write_text(core.dumps(doc), encoding="utf-8")
    return table


def request():
    req = json.loads(files("hksop.realization").joinpath("relay.json").read_text(encoding="utf-8"))
    doc, layout = req["document"], req["placement"]
    doc["vectors"]["I"]["v"].update(qRe=0, qIm=380000)
    for name in ("D1", "L1", "D2", "L2", "D3"):
        params = doc["maps"][name]["params"]
        params["fields"] = list(doc["vectors"]["I"]["v"])
        if name.startswith("L"):
            params["aperture"] = dict(incidence_deg=0, max_loss=0.001)
        else:
            params["length"] = 25 if name == "D2" else 37.5
    layout.pop("beam_radius_mm", None)
    layout["board"]["size_mm"] = [125, 75, 12.5]
    layout["ports"]["I"]["point_mm"] = [12.5, 37.5, 62.5]
    layout["ports"]["A"]["point_mm"] = [112.5, 37.5, 62.5]
    layout["search"] = dict(budget=4, movable={"L2": 1})
    layout["stations"] = {
        "L1": dict(auto=True, requirements=dict(motion=dict(axis="yaw", value=1))),
        "L2": dict(auto=True, filters=dict(diameter_mm=50.8)),
    }
    return req


@unittest.skipUnless(find_spec("OCP"), "optional CAD extra")
class AssemblySelection(unittest.TestCase):
    def test_aperture_upgrade_then_resolve_base_collision(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        table = install(root)
        self.enterContext(patch.dict(os.environ, HKSOP_LIBRARY=str(root)))
        self.enterContext(patch.object(catalog, "_parts", return_value=table))
        folder = root / "out"
        report = pipeline.build(request(), folder)

        def read(name):
            return core.loads((folder / name).read_text(encoding="utf-8"))

        search = read("selection.json")
        self.assertEqual(report["state"], "pass", search)
        self.assertFalse(report["manufacturing_released"])
        small, collision, retry, winner = search["trials"]
        self.assertEqual(small["stations"]["L1"], dict(sku="TEST-1-INCH", record="kit-1"))
        self.assertEqual(small["result"]["state"], "fail")
        self.assertIn("clearance", small["result"]["reason"])
        self.assertEqual(collision["stations"]["L1"], dict(sku="TEST-2-INCH", record="kit-2"))
        self.assertGreater(collision["result"]["collisions"], 0)
        self.assertEqual(retry["result"]["state"], "fail")
        self.assertEqual(search["chosen_trial"], winner["trial"])
        self.assertEqual(winner["lengths_mm"], {"D2": 37.5, "D3": 25})
        scene, verification = read("02-scene.json"), read("03-verification.json")
        self.assertEqual(scene["selection"], verification["selection"])
        entry = scene["selection"]["L1"]
        self.assertEqual(
            [entry[k] for k in ("mount", "base", "adjustment")],
            ["mount-2", "base-2", "adjustment-2"],
        )
        self.assertEqual(entry["evidence"]["motion"]["state"], "candidate")
        self.assertEqual(entry["step_sha256"], entry["optical"]["step_sha256"])
        self.assertEqual(
            {s["id"]: s["anchor_mm"] for s in scene["stations"]},
            {"L1": [50, 37.5], "L2": [87.5, 37.5]},
        )
        self.assertEqual(verification["state"], "pass")
        # The second entrance must use the propagated beam at the new separation.
        # For f=100 and a near-collimated input, w2/w1 is about 1 - 37.5/100.
        stops = verification["apertures"]
        self.assertEqual(stops["L2"]["radius_source"], "q")
        self.assertAlmostEqual(
            float(stops["L2"]["radius_mm"] / stops["L1"]["radius_mm"]), 0.625, places=5
        )
        self.assertEqual(verification["verified_mounts"], {"L1": 1, "L2": 1})
        self.assertEqual(
            {k: r["solids"] for k, r in verification["readback"].items()},
            {"BOARD": 1, "L1.body": 3, "L1.glass": 1, "L2.body": 3, "L2.glass": 1},
        )
        self.assertGreater(verification["counts"]["beam_distance_tests"], 0)
        for key in ("collisions", "obstructions", "internal_collisions"):
            self.assertEqual(verification[key], [])
