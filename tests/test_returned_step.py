"""End-to-end installation using synthetic, local CAD. Never reads a lab pack."""

import json
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from hksop.design import adjustments as mount_design
from hksop.design.layout import layout
from hksop.language import core
from hksop.library import directory, module
from hksop.realization import mounts
from hksop.tools import run as tool_run


def run(action, request):
    # Reproduce the original v1 archive, including its historical reservation.
    if action == "layout":
        return mount_design.run(core.loads(core.dumps(request)), layout, replay=True)
    return tool_run(action, request)


@unittest.skipUnless(
    find_spec("OCP") and find_spec("hksop_creator"), "Integration requires Creator and CAD"
)
class Return(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.pair = core.loads(
            (Path(__file__).parent / "fixtures/archived-adjustable.json").read_text()
        )

    def _return(self, request):
        from hksop_creator import build, mount_cad

        from hksop.library import mounts as old

        folder = self.path / "M"
        pending = run("layout", request)
        self.assertEqual(pending["state"], "unknown")
        fixture = old.legacy_recipe(pending["wishes"]["M"])
        parts = mount_cad.assemble(fixture["mapping"]["meta"]["mount"])
        build._create(fixture, folder, lambda path: mount_cad.write(path, parts))
        full = dict(request, modules=[module.read(folder)])
        result = run("layout", full)
        self.assertEqual(result["state"], "pass")
        return full, result, [folder]

    def test_with_and_without_standard_geometry(self):
        import test_realization
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        from OCP.gp import gp_Pnt

        from hksop.cad import solids

        # Keep the fixture ID separate from the actual public kit.
        source = directory.lookup

        def lookup(name):
            return source("new-lens-filter" if name == "k" else name)

        self.enterContext(patch.object(directory, "lookup", lookup))
        for node in self.pair["nodes"][3:]:
            node["center_mm"][1] = 200
        self.pair["placement"]["stations"]["L"]["record"] = "k"
        args = self._return(self.pair)
        self.assertEqual(args[1]["kept_standard"], ["L"])
        with patch("hksop.storage.library.attached", return_value=None):
            with self.assertRaisesRegex(core.Unknown, "Library"):
                mounts.build(*args, self.path / "missing")
        self.assertFalse((self.path / "missing").exists())
        fixture = test_realization.Review()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        plate = solids.board(
            dict(size_mm=[35, 35, 5], origin_mm=[5, 5], pitch_mm=25, hole_diameter_mm=6.4)
        )
        base = solids.transform(
            plate, [[1, 0, 0, -17.5], [0, 1, 0, -17.5], [0, 0, 1, 5], [0, 0, 0, 1]]
        )
        glass = BRepPrimAPI_MakeBox(gp_Pnt(-2, -5, 57.5), 4, 10, 10).Shape()
        path = self.path / "fixture.step"
        solids.export({"kit": solids.compound([base, glass])}, path)
        part, kit = fixture.install(path.read_bytes())
        kit["interfaces"].update(
            mountingHoleOffsetsMm=[dict(xMm=x, yMm=y) for x in (-12.5, 12.5) for y in (-12.5, 12.5)]
        )

        def register():
            (fixture.root / "library.json").write_text(
                json.dumps(dict(format="HKSOP-Library/1", revision="fixture", records=[part, kit]))
            )

        register()
        with self.assertRaisesRegex(core.Unknown, "optical member"):
            mounts.build(*args, self.path / "unregistered")
        registration = dict(members=[1], step_sha256=kit["assets"][0]["sha256"], clear_radius_mm=3)
        kit["interfaces"]["opticalRegistration"] = registration
        register()
        dest = self.path / "ok"
        result = mounts.build(*args, dest)
        self.assertEqual(result["stations"], ["L", "M"])
        evidence = core.loads((dest / "verification.json").read_text())
        self.assertLess(evidence["stations"]["M"]["miss_mm"], 1e-5)
        self.assertEqual(evidence["registered"]["L"]["step_sha256"], registration["step_sha256"])
        self.assertFalse(evidence["manufacturing_released"])
        self.assertEqual(evidence["geometry"]["counts"]["beam_excluded"], 4)
        with self.assertRaises(FileExistsError):
            mounts.build(*args, dest)
        registration["step_sha256"] = "a" * 64
        register()
        with self.assertRaisesRegex(core.Unknown, "out of date"):
            mounts.build(*args, self.path / "stale")
        registration["step_sha256"] = kit["assets"][0]["sha256"]
        register()
        fixture.step.write_bytes(b"changed")
        with self.assertRaisesRegex(core.Unknown, "asset|digest"):
            mounts.build(*args, self.path / "changed")
        self.assertFalse((self.path / "changed").exists())

    def test_reject_relabelled_blank_even_if_the_new_step_digest_is_consistent(self):
        from hksop_creator import mount_cad

        req = core.loads(
            (Path(__file__).parents[1] / "docs/examples/adjustable-mirror.json").read_text()
        )
        full, result, folders = self._return(req)
        step = folders[0] / module.STEP_NAME
        parts = mount_cad.read(step)
        parts["Front25"] = mount_cad._pose(parts["Front25"], (0, 0, 1))
        mount_cad.write(step, parts)
        changed = full["modules"][0]
        changed["document"]["meta"]["step"] = module.step_info(step)
        (folders[0] / module.MAP_NAME).write_text(core.dumps(changed))
        with self.assertRaisesRegex(ValueError, "changed"):
            mounts.build(full, result, folders, self.path / "swap")
        # Pure mapping replay cannot inspect a local STEP. The separate assembly check must.
        r = run("layout", full)
        with self.assertRaisesRegex(ValueError, "STEP"):
            mounts.build(full, r, folders, self.path / "shift")
        self.assertFalse((self.path / "shift").exists())
