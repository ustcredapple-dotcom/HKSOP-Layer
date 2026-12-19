"""Complete-kit screening with synthetic BOMs. No library attachment required."""

import unittest
from copy import deepcopy

from hksop.language import core
from hksop.library import records
from hksop.realization.matching import candidates

STEP = dict(role="step", extension="step", bytes=20, sha256="a" * 64)
OPTICAL = dict(step_sha256=STEP["sha256"], members=[3], clear_radius_mm=3)


def part(key, kind, model, brand="Custom"):
    return dict(
        id=key,
        name=key,
        type="part",
        kind=kind,
        model=model,
        brand=brand,
        revision="R1",
        status="review",
        source={"id": key},
        interfaces={},
        physics={},
        geometry={},
        assets=[],
        limitations=[],
        manufacturing={},
        manufacturing_released=False,
        bom=[],
    )


def fixture():
    glass = part("glass", "lens", "BCX10613-A", "LBTEK")
    holder = part("holder", "mount", "fixture-holder")
    base = part("pedestal", "post", "fixture-base")
    stage = part("stage", "adjustment", "fixture-yaw")
    stage["interfaces"]["motion"] = {
        "axis": "yaw",
        "mode": "indexed",
        "mount": "post",
        "range": [-2, 2],
        "live": False,
        "step": 1,
        "hold": False,
        "bases": ["fixture-base"],
    }
    kit = part("mounted", "lens_filter", "whole")
    kit.update(
        type="kit",
        assets=[dict(STEP)],
        geometry={"placementAllowed": True},
        bom=[dict(id=r["id"], quantity=1) for r in (base, holder, glass)],
        physics={
            "candidate_operations": ["bench_lens"],
            "opticalSlots": [{"type": "lens", "replacesComponentId": "glass", "diameterMm": 25.4}],
        },
        interfaces=dict(
            opticalDatumVerified=True,
            opticalCenterMm=dict(xMm=0, yMm=0),
            mountingHoleOffsetsMm=[dict(xMm=0, yMm=0)],
            opticalSurfaceAngleDeg=90,
            opticalAxisHeightMm=62.5,
        ),
    )
    doc = dict(format=records.FORMAT, revision="test", records=[glass, holder, base, stage, kit])
    return records.index(core.loads(core.dumps(doc)))


class Matching(unittest.TestCase):
    def setUp(self):
        self.index = fixture()
        self.kit = self.index["mounted"]
        self.req = {"optical": deepcopy(OPTICAL), "wavelength_nm": 532}

    def query(self, **changes):
        data = candidates(self.index, "lens", "BCX10613-A", requirements=self.req | changes)
        self.assertFalse(data["manufacturing_released"])
        for key in ("options", "pending", "rejected"):
            for entry in data[key]:
                self.assertEqual(entry["auto_eligible"], key == "options")
                self.assertEqual(bool(entry["reasons"]), key != "options")
        core.dumps(data)
        return data

    def test_assembled_nominal_kit_with_explicit_limits(self):
        before = deepcopy((self.index, self.req))
        (option,) = self.query(
            record="mounted", mount="holder", base="fixture-base", height_mm=62.5
        )["options"]
        self.assertEqual(option["step_sha256"], STEP["sha256"])
        self.assertEqual(option["evidence"]["installed"], "glass")
        self.assertEqual((option["base"], option["mount"]), ("pedestal", "holder"))
        self.assertIsNone(option["adjustment"])
        self.assertEqual(len(option["bom"]), 3)
        option["optical"]["members"].clear()
        self.assertEqual((self.index, self.req), before)

    def test_missing_or_conflicting_optical_registration(self):
        self.req.pop("optical")
        self.assertTrue(self.query()["pending"])
        self.kit["interfaces"]["opticalRegistration"] = dict(OPTICAL)
        self.assertTrue(self.query()["options"])
        self.assertTrue(self.query(optical=dict(OPTICAL, members=[2]))["rejected"])
        self.kit["assets"][0]["sha256"] = "b" * 64
        self.assertTrue(self.query()["rejected"])

    def test_catalog_band_sizing_and_role(self):
        self.assertTrue(self.query(wavelength_nm=399)["rejected"])
        self.assertTrue(self.query(wavelength_nm=None)["pending"])
        self.assertTrue(self.query(height_mm=75)["rejected"])
        self.assertTrue(self.query(base="holder")["rejected"])
        self.assertTrue(self.query(optical=dict(OPTICAL, clear_radius_mm=13))["rejected"])
        self.kit["physics"]["opticalSlots"][0]["diameterMm"] = 12
        self.assertTrue(self.query()["rejected"])

    def test_never_reuse_geometry_for_other_glass(self):
        self.index["glass"]["model"] = "CX10613-A"
        self.assertTrue(self.query()["rejected"])
        self.kit["physics"]["opticalSlots"][0].pop("replacesComponentId")
        self.assertTrue(self.query()["pending"])
        self.assertFalse(self.query()["options"])

    def test_loose_part_never_attached_implicitly(self):
        req = dict(axis="yaw", value=1)
        self.assertTrue(self.query(motion=req)["pending"])
        self.assertTrue(self.query(adjustment="stage")["pending"])
        self.kit["bom"].append(dict(id="stage", quantity=1))
        (option,) = self.query(motion=req, adjustment="stage")["options"]
        self.assertEqual(option["adjustment"], "stage")
        for bad in (dict(axis="pitch"), dict(value=3), dict(value=0.5), dict(live=True)):
            self.assertTrue(self.query(motion=req | bad)["rejected"])
        self.assertTrue(self.query(motion=req | dict(accuracy=0.1))["pending"])
        self.index["stage"]["interfaces"]["motion"]["hold"] = True
        self.assertIn("stage", self.query()["rejected"][0]["reasons"][0])

    def test_transitive_hold_and_missing_kit_proof(self):
        self.index["holder"]["bom"] = [dict(id="stage", quantity=1)]
        self.index["stage"]["status"] = "blocked"
        self.assertTrue(self.query()["rejected"])
        self.index["stage"]["status"] = "review"
        self.kit["assets"][0]["role"] = "reference"
        self.assertTrue(self.query()["pending"])
        self.kit["assets"][0]["role"] = "step"
        self.kit["interfaces"]["opticalDatumVerified"] = False
        self.assertTrue(self.query()["pending"])

    def test_invalid_request_or_missing_component(self):
        with self.assertRaises(ValueError):
            self.query(mountType="unused")
        self.assertTrue(self.query(record="missing")["pending"])
        self.assertTrue(self.query(record="pedestal")["rejected"])
        self.kit["bom"] = [dict(id="glass", quantity=1)]
        self.assertTrue(self.query()["pending"])

    def test_declared_mount_and_base_for_generic_part_kinds(self):
        self.index["holder"]["kind"] = self.index["pedestal"]["kind"] = "mechanical"
        self.assertTrue(self.query()["pending"])
        self.kit["interfaces"].update(mountId="holder", baseId="pedestal")
        self.assertTrue(self.query()["options"])
        self.kit["interfaces"].update(mountId="glass")
        self.assertTrue(self.query()["rejected"])
