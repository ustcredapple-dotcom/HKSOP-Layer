"""End-to-end contract using an isolated analytic fixture, never a lab pack."""

import base64
import json
import os
import subprocess
import sys
import unittest
from hashlib import sha256
from importlib.resources import files
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree

from hksop.language import core
from hksop.mcp import Results
from hksop.realization import pipeline, scene
from hksop.tools import run


def example():
    return json.loads(files("hksop.realization").joinpath("relay.json").read_text(encoding="utf-8"))


class Review(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "out"
        self.request = example()

    def test_logic_is_self_contained_and_cli_never_overwrites(self):
        cmd = [
            sys.executable,
            "-B",
            "-m",
            "hksop",
            "realize",
            "--example",
            "relay",
            "--through",
            "logic",
            "--bundle",
            str(self.output),
        ]
        first = subprocess.run(cmd, capture_output=True, check=True)
        self.assertEqual(json.loads(first.stdout)["state"], "pass")
        image = self.output / "01-logic.svg"
        self.assertTrue(ElementTree.parse(image).getroot().tag.endswith("svg"))
        self.assertFalse((self.output / "02-board.svg").exists())
        self.assertEqual(
            image.read_text(encoding="utf-8"),
            run("schematic", {"document": self.request["document"]})["svg"],
        )
        second = subprocess.run(cmd, capture_output=True)
        self.assertEqual(second.returncode, 2)
        self.assertEqual((self.output / "manifest.json").read_bytes(), first.stdout.rstrip())

    def test_working_point_failure_retains_trace_only(self):
        self.request["document"]["constraints"][0]["rhs"] = 99
        with patch("hksop.storage.library.attached", side_effect=AssertionError):
            result = pipeline.build(self.request, self.output)
        self.assertEqual(result["state"], "fail")
        self.assertEqual(len(result["stages"]), 1)
        self.assertIn("01-trace.json", result["files"])
        self.assertIn("index.html", result["files"])
        self.assertFalse(any(k.startswith(("02", "03")) for k in result["files"]))

    def test_no_library_cannot_be_silently_replaced_with_a_drawing(self):
        with patch("hksop.storage.library.attached", return_value=None):
            result = pipeline.build(self.request, self.output)
        self.assertEqual([r["state"] for r in result["stages"]], ["pass", "unknown"])
        self.assertNotIn("02-board.svg", result["files"])

    def test_non_nominal_rays_are_never_drawn_as_nominal(self):
        self.request["document"]["vectors"]["I"]["v"]["da"] = 5
        result = pipeline.build(self.request, self.output)
        self.assertEqual(result["state"], "unknown")
        self.assertIn("Off-axis", result["stages"][-1]["reason"])

    def test_mcp_scope_and_cache(self):
        client = Results()
        key = client.put(self.request)

        def make():
            return client.invoke(
                "realize",
                {"document": {"$result": key, "pointer": "/document"}, "through": "logic"},
            )

        result = make()
        ref = {"id": result["bundle_id"], "name": "01-logic.svg"}
        raw = base64.b64decode(client.invoke("read_artifact", ref)["base64"], validate=True)
        self.assertEqual(sha256(raw).hexdigest(), result["files"]["01-logic.svg"]["sha256"])
        for extra in (
            dict(offset=-1),
            dict(name="../request.json"),
            dict(name="03-assembly.step"),
            dict(id=key),
        ):
            with self.assertRaises(ValueError):
                client.invoke("read_artifact", ref | extra)
        for _ in range(3):
            make()
        with self.assertRaises(ValueError):
            client.invoke("read_artifact", ref)
        for tmp, _ in client.bundles.runs.values():
            tmp.cleanup()

    def install(self, content=b"fixture"):
        digest = sha256(content).hexdigest()
        assets = self.root / "assets"
        assets.mkdir(exist_ok=True)
        self.step = assets / (digest + ".step")
        self.step.write_bytes(content)
        part = dict(
            id="lens",
            type="part",
            name="Fixture lens",
            status="review",
            source={"id": "fixture"},
            brand="LBTEK",
            model="BCX10613-A",
            kind="lens",
            revision="v1",
            physics={},
            interfaces={},
            geometry={},
            bom=[],
            assets=[],
            limitations=[],
            manufacturing={},
            manufacturing_released=False,
        )
        offset = {"xMm": 0, "yMm": 0}
        kit = dict(
            part,
            id="k",
            type="kit",
            physics=dict(opticalSlots=[dict(type="lens", replacesComponentId="lens")]),
            geometry={"placementAllowed": True},
            bom=[dict(id="lens", quantity=1)],
            assets=[dict(role="step", sha256=digest, extension="step", bytes=len(content))],
            interfaces=dict(
                opticalAxisHeightMm=62.5,
                opticalCenterMm=offset,
                opticalSurfaceAngleDeg=90,
                mountingHoleOffsetsMm=[offset],
                opticalDatumVerified=True,
            ),
        )
        (self.root / "library.json").write_text(
            json.dumps(dict(format="HKSOP-Library/1", revision="fixture", records=[part, kit])),
            encoding="utf-8",
        )
        for spec in self.request["placement"]["stations"].values():
            spec.update(
                record="k", optical=dict(members=[1], step_sha256=digest, clear_radius_mm=3)
            )
        self.enterContext(patch.dict(os.environ, HKSOP_LIBRARY=str(self.root)))
        return part, kit

    def test_grid_direction_endpoint_and_dependency_gates(self):
        part, kit = self.install()

        def resolve():
            return scene.resolve(
                **dict(
                    doc=core.loads(core.dumps(self.request["document"])),
                    setup=core.loads(core.dumps(self.request["placement"])),
                    index=core.loads(core.dumps({"lens": part, "k": kit})),
                )
            )

        self.assertEqual(resolve()["stations"][0]["anchor_mm"], [112.5, 62.5])
        part["status"] = "blocked"
        with self.assertRaisesRegex(core.Unknown, "blocked"):
            resolve()
        part["status"] = "review"
        self.request["placement"]["ports"]["A"]["dir"] = [0, 1, 0]
        with self.assertRaisesRegex(ValueError, "residual"):
            resolve()
        self.request["placement"]["stations"]["L1"]["yaw_deg"] = 90
        with self.assertRaisesRegex(ValueError, "through axis"):
            resolve()
        self.request["document"]["maps"]["D1"]["params"]["length"] = 76
        with self.assertRaisesRegex(ValueError, "misses a board hole"):
            resolve()

    def test_reject_mismatched_optics_before_step(self):
        self.install()
        for field in ("focal_mm", "band"):
            req = example()
            req["placement"] = self.request["placement"]
            if field == "focal_mm":
                req["document"]["maps"]["L1"]["params"]["focal"] = 50
            else:
                req["document"]["vectors"]["I"]["v"]["lambda"] = 900
            result = pipeline.build(req, self.root / field)
            self.assertEqual(result["state"], "fail", result)
            self.assertIn(field, result["stages"][-1]["reason"])
            self.assertNotIn("02-board.svg", result["files"])

    def test_oblique_pbs_is_not_a_registered_port(self):
        station = dict(
            id="PBS",
            optical=None,
            yaw_deg=90,
            interface=dict(pbsDiagonalAngleLocalDeg=135, openPortsLocalDeg=[0, 90, 180, 270]),
        )
        self.assertEqual(len(scene._directions(station, "pbs", [1, 0, 0])), 2)
        with self.assertRaisesRegex(ValueError, "open splitter port"):
            scene._directions(station, "pbs", [0.6, 0.8, 0])

    def test_replaced_step_revokes_old_optical_registration(self):
        self.install()
        self.request["placement"]["stations"]["L1"]["optical"]["step_sha256"] = "0" * 64
        result = pipeline.build(self.request, self.output)
        self.assertEqual(result["state"], "unknown")
        self.assertIn("out of date", result["stages"][-1]["reason"])

    @unittest.skipUnless(find_spec("OCP"), "optional CAD extra")
    def test_real_step_round_trip_and_rejection_of_modified_geometry(self):
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        from OCP.gp import gp_Pnt

        from hksop.cad import solids

        plate = solids.board(
            dict(size_mm=[25, 25, 5], origin_mm=[12.5, 12.5], pitch_mm=12.5, hole_diameter_mm=6.4)
        )
        base = solids.transform(
            plate, [[1, 0, 0, -12.5], [0, 1, 0, -12.5], [0, 0, 1, 5], [0, 0, 0, 1]]
        )
        glass = BRepPrimAPI_MakeBox(gp_Pnt(-2, -5, 57.5), 4, 10, 10).Shape()
        path = self.root / "part.step"
        solids.export({"kit": solids.compound([base, glass])}, path)
        self.install(path.read_bytes())
        result = pipeline.build(self.request, self.output)
        self.assertEqual([row["state"] for row in result["stages"]], ["pass"] * 3, result)
        self.assertFalse(result["manufacturing_released"])
        for name, row in result["files"].items():
            self.assertEqual(sha256((self.output / name).read_bytes()).hexdigest(), row["sha256"])
        for name in (
            "03-assembly.step",
            "03-verification.json",
            "03-viewer.html",
            "03-preview.png",
            "02-board.svg",
            "index.html",
        ):
            self.assertGreater(result["files"][name]["bytes"], 200)
        self.step.write_bytes(b"!" * self.step.stat().st_size)
        bad = pipeline.build(self.request, self.root / "bad")
        self.assertEqual(bad["state"], "unknown")
        self.assertIn("digest mismatch", bad["stages"][-1]["reason"])
        self.assertNotIn("03-assembly.step", bad["files"])
