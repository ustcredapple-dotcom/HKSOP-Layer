"""Synthetic fixed-pose registration, independent of CAD and attached hardware."""

import unittest
from contextlib import nullcontext
from fractions import Fraction as Q
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from hksop import cad
from hksop.engine.pipeline import compile_case
from hksop.engine.point import evaluate
from hksop.language import core
from hksop.library import kits
from hksop.realization import geometry, pipeline, scene


class KitScene(unittest.TestCase):
    def setUp(self):
        # A noncentral optic on a post, 90 degrees of yaw and a 3:4:5 surface normal.
        holes = [[i, j] for i in (-10, 10) for j in (-10, 10)]
        self.pose = dict(
            sku="test",
            limitations="Nominal pose only",
            kind="kit",
            family="LL-UMA1",
            revision="v1",
            step_sha256="a" * 64,
            datum_mm=[1, 2, 60],
            holes_mm=holes,
            incident=[1, 0, 0],
            normal=[Q(-4, 5), Q(3, 5), 0],
            directions={"T": [1, 0, 0], "R": [Q(-7, 25), Q(24, 25), 0]},
            aperture_mm=10,
            bounds_mm=[-15, -15, 0, 15, 15, 80],
        )
        self.enterContext(patch.object(kits, "get", return_value=self.pose))
        self.data = dict(
            opticalDatumVerified=True,
            opticalCenterMm=dict(xMm=1, yMm=2),
            opticalAxisHeightMm=60,
            mountingHoleOffsetsMm=[dict(xMm=x, yMm=y) for x, y in reversed(holes)],
        )
        self.record = dict(
            type="kit",
            kind="filter",
            name="Test optic",
            model="test",
            status="review",
            revision="v1",
            geometry=dict(placementAllowed=True),
            physics=dict(kit_map="test", candidate_operations=["bench_kit"]),
            assets=[dict(role="step", sha256="a" * 64)],
            interfaces=self.data,
            limitations=[],
            bom=[],
        )
        self.doc = kits.kit_map({"sku": "test"})["request"]["document"]
        self.doc["vectors"]["Start"] = self.doc["vectors"].pop("I")
        self.doc["vectors"]["I"] = {}
        self.doc["root"] = "System"
        self.mapping = self.doc["maps"]["K"]
        self.doc["maps"].update(
            Leg={
                "op": "bench_space",
                "in": ["Start"],
                "out": ["I"],
                "params": dict(length=40, fields=list(self.mapping["params"]["fields"])),
            },
            System={"op": "group", "children": ["Leg", "K"], "in": ["Start"], "out": ["T", "R"]},
        )
        self.setup = dict(
            board=dict(size_mm=[160, 160, 10], pitch_mm=20, origin_mm=[10, 10], hole_diameter_mm=6),
            beam_radius_mm=4,
            stations={"station": dict(record="ref", yaw_deg=90)},
            ports={
                "Start": dict(point_mm=[78, 41, 60], dir=[0, 1, 0]),
                "T": dict(point_mm=[78, 81, 60], dir=[0, 1, 0]),
                "R": dict(point_mm=[78, 81, 60], dir=[Q(-24, 25), Q(-7, 25), 0]),
            },
        )

    def resolve(self):
        return scene.resolve(self.doc, self.setup, {"ref": self.record})

    def one_port(self, port):
        other = "T" if port == "R" else "R"
        del self.pose["directions"][other]
        del self.setup["ports"][other]
        del self.doc["vectors"][other]
        self.doc["maps"]["System"]["out"] = self.mapping["out"] = [port]

    def test_pose_matches_logic_and_preserves_transmitted_then_reflected_order(self):
        # 10 mm stop at cos(theta)=0.8 has a 4 mm projected radius.
        # The 4 mm boundary used before the engineering margin is no longer valid.
        self.mapping["params"].update(beam_radius_um=2000, trim_urad=0)
        trace = evaluate(compile_case(self.doc, ["bench@1"], [], []))
        self.assertTrue(all(item["satisfied"] for item in trace["comparisons"]))
        model = self.resolve()
        row = model["stations"][0]
        self.assertEqual(row["anchor_mm"], [80, 80])
        self.assertEqual(row["center_mm"], [78, 81, 60])
        self.assertEqual(row["kit_map"], "test")
        self.assertEqual(list(row["directions"]), ["T", "R"])
        for error in model["residuals"].values():
            self.assertLess(error["angle_deg"], 1e-9)

    def test_old_bare_projected_radius_is_no_longer_acceptable(self):
        self.mapping["params"].update(beam_radius_um=4000, trim_urad=0)
        with self.assertRaisesRegex(ValueError, "Beam exceeds"):
            evaluate(compile_case(self.doc, ["bench@1"], [], []))

    def test_stale_or_conflicting_registration(self):
        for key, value in (
            ("physics", {"kit_map": "other"}),
            ("assets", [dict(role="step", sha256="b" * 64)]),
            ("revision", "v2"),
            ("kind", "mirror"),
            ("interfaces", dict(self.data, opticalCenterMm=dict(xMm=21, yMm=2))),
            ("interfaces", dict(self.data, nominalNormal=[1, 0, 0])),
            ("interfaces", dict(self.data, opticalFrontNormalDeg=0)),
            ("interfaces", dict(self.data, referenceApertureMm=12)),
            (
                "interfaces",
                dict(self.data, mountingHoleOffsetsMm=self.data["mountingHoleOffsetsMm"][:2]),
            ),
        ):
            with self.subTest(key=key, value=value), patch.dict(self.record, {key: value}):
                with self.assertRaisesRegex(ValueError, "Kit .*mismatch"):
                    self.resolve()

    def test_reversed_incidence_is_not_a_through_axis(self):
        self.setup["ports"]["Start"] = dict(point_mm=[78, 121, 60], dir=[0, -1, 0])
        with self.assertRaisesRegex(ValueError, "incident direction"):
            self.resolve()

    def test_projected_diameter_and_registration_are_both_limits(self):
        self.setup["beam_radius_mm"] = Q(41, 10)
        with self.assertRaisesRegex(ValueError, "projected aperture"):
            self.resolve()
        self.setup["beam_radius_mm"] = Q(33, 10)
        self.data["opticalRegistration"] = dict(
            step_sha256=self.pose["step_sha256"], members=[1], clear_radius_mm=4
        )
        with self.assertRaisesRegex(ValueError, "projected aperture"):
            self.resolve()

    def test_mechanical_trim_and_beam_mismatch(self):
        self.mapping["params"]["trim_urad"] = 1
        with self.assertRaisesRegex(core.Unknown, "mechanical pose"):
            self.resolve()
        self.mapping["params"].update(trim_urad=0, beam_radius_um=2000)
        self.setup["beam_radius_mm"] = 1
        with self.assertRaisesRegex(ValueError, "smaller than graph"):
            self.resolve()

    def test_aperture_offset_factor_requires_explicit_mechanical_pose(self):
        self.one_port("T")
        self.pose.update(family="XYC1", normal=[-1, 0, 0])
        self.record["kind"] = "aperture"
        self.doc["factors"] = {"Y": dict(role="fixed", value=0, unit="um")}
        self.mapping["params"]["center_um"] = [0, "@Y"]
        self.resolve()
        self.doc["factors"]["Y"]["value"] = 1
        with self.assertRaisesRegex(core.Unknown, "mechanical pose"):
            self.resolve()

    def test_flip_in_housing_limits_reflection(self):
        self.one_port("R")
        self.record["kind"] = "mirror"
        self.pose.update(family="FM01", housing_radius_mm=3)
        with self.assertRaisesRegex(ValueError, "housing clearance"):
            self.resolve()
        self.setup["beam_radius_mm"] = 3
        self.resolve()

    def test_parked_flip_keeps_housing_and_grants_no_glass_exemption(self):
        self.one_port("T")
        self.record["kind"] = "mirror"
        self.pose.update(family="FM01", housing_radius_mm=4, normal=None, aperture_mm=None)
        self.assertIsNone(self.resolve()["stations"][0]["optical"])
        self.setup["beam_radius_mm"] = 5
        with self.assertRaisesRegex(ValueError, "housing clearance"):
            self.resolve()
        self.setup["beam_radius_mm"] = 4
        self.setup["stations"]["station"]["optical"] = dict(
            step_sha256=self.pose["step_sha256"], members=[0], clear_radius_mm=9
        )
        with self.assertRaisesRegex(core.Unknown, "Parked mirror"):
            self.resolve()

    def test_bound_kit_open_surfaces_stop_before_assembly(self):
        self.setup["beam_radius_mm"] = 2  # Isolate open surfaces from the aperture gate.
        # Supply the SKU through a component binding, not through the source graph.
        del self.mapping["hardware"], self.mapping["params"]["kit"]
        request = dict(document=self.doc, placement=self.setup, catalogs=[kits.bind("test", ["K"])])
        backend = Mock()
        backend.kernel.side_effect = nullcontext
        backend.load_projection.return_value = ("open", False)
        backend.mounting_holes.return_value = [(x, y, 3) for x in (70, 90) for y in (70, 90)]
        backend.triangles.return_value = [[(60, 60, 0), (98, 70, 0), (72, 80, 60)]]
        with (
            TemporaryDirectory() as temp,
            patch.object(cad, "solids", backend, create=True),
            patch.object(pipeline.library, "attached", return_value=Path(temp)),
            patch.object(
                pipeline.library, "read", return_value=("fixture", {"ref": self.record}, {})
            ),
            patch.object(geometry, "asset_path", return_value=Path(temp) / "mock.step"),
        ):
            folder = Path(temp) / "result"
            result = pipeline.build(request, folder)
            self.assertEqual(
                [s["state"] for s in result["stages"]], ["pass", "pass", "unknown"], result
            )
            model = core.loads((folder / "02-scene.json").read_text(encoding="utf-8"))
            self.assertTrue(model["stations"][0]["projection_only"])
            self.assertEqual(model["beams"][0]["exclude"], [])
            self.assertIn("02-board.svg", result["files"])
            self.assertNotIn("03-assembly.step", result["files"])
            self.assertFalse(result["manufacturing_released"])
            backend.members.assert_not_called()
            backend.export.assert_not_called()
