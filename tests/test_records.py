"""The parts library and its host-owned attachment, in an isolated temporary home."""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hksop import services
from hksop.library import adjustments, records
from hksop.storage import library


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.base / "home"
        self.enterContext(patch.dict(os.environ, HKSOP_HOME=str(self.home)))
        os.environ.pop("HKSOP_LIBRARY", None)
        self.root = self.base / "catalog"
        self.body = b"ISO-10303-21;\nEND-ISO-10303-21;\n"
        self.asset = dict(
            role="step",
            extension="step",
            bytes=len(self.body),
            sha256=hashlib.sha256(self.body).hexdigest(),
        )
        self.kit = dict(
            id="kit-1",
            type="kit",
            name="Mount assembly",
            kind="mount",
            brand="Test",
            model="M1",
            revision="1",
            source={"id": "fixture"},
            geometry={},
            physics={},
            interfaces={"diameter_mm": 25},
            manufacturing={},
            manufacturing_released=False,
            assets=[self.asset],
            bom=[{"id": "plate", "quantity": 2}],
            status="review",
            limitations=[],
        )
        self.part = dict(
            self.kit, id="plate", type="part", name="Plate", model="P1", bom=[], assets=[]
        )
        self.document = dict(format=records.FORMAT, revision="r1", records=[self.kit, self.part])
        self.priority = dict(
            format="HKSOP-Priorities/1",
            revision="r1",
            entries={"kit-1": dict(tier=1, uses=4, designs=2, basis="fixture")},
        )
        self.file = self.write_library(self.root)

    def write_library(self, root):
        (root / "assets").mkdir(parents=True)
        for name, data in (("library", self.document), ("priorities", self.priority)):
            (root / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
        path = root / "assets" / (self.asset["sha256"] + ".step")
        path.write_bytes(self.body)
        return path

    def test_blocked_child_excludes_all_parent_assemblies(self):
        self.part.update(status="blocked", limitations=["contact"])
        motor = dict(
            self.kit,
            id="motor",
            bom=[{"id": "kit-1", "quantity": 1}],
            interfaces={
                "motion": {
                    "axis": "yaw",
                    "range": [-10, 10],
                    "mode": "continuous",
                    "mount": "post",
                    "hold": False,
                    "live": False,
                }
            },
        )
        self.document["records"].append(motor)
        self.write_library(self.base / "held")
        library.attach(self.base / "held")
        self.assertEqual(services.dispatch("components", {})["matched"], 0)
        self.assertEqual(services.dispatch("components", {"id": "motor"})["blocked_by"], ["plate"])
        result = services.dispatch("adjustment", {"requirements": {"axis": "yaw", "value": 2}})
        self.assertFalse(result["candidates"])
        self.assertEqual(result["withheld"][0]["state"], "blocked")

    def test_reviewed_mechanism_has_a_separate_geometry_result(self):
        row = adjustments.get("AI21-C-R1")
        request = {"requirements": {"axis": "yaw", "value": 45, "post_clock_deg": 270}}
        offline = services.dispatch("adjustment", request)
        self.assertEqual(offline["state"], "unconfigured")
        self.assertFalse(offline["candidates"])
        self.assertIn(row["sku"], [r["sku"] for r in offline["withheld"]])

        kit = dict(
            self.kit,
            id=row["record_id"],
            model=row["sku"],
            revision=row["revision"],
            kind="adjustment",
            physics={"adjustment_sku": row["sku"]},
            geometry={"placementAllowed": False},
            interfaces={"motion": adjustments.specification(row)},
            status="blocked",
            limitations=["Check locking"],
            assets=[
                dict(self.asset, sha256=row["step_sha256"]),
                dict(self.asset, role="mesh", extension="glb", sha256=row["mesh_sha256"]),
            ],
        )
        # Attachment metadata only. Do not claim that these assets have been audited.
        self.document["records"].append(kit)
        with (
            patch.object(library, "attached", return_value=self.root),
            patch.object(library, "read", return_value=("r1", records.index(self.document), {})),
        ):
            result = services.dispatch("adjustment", request)
        self.assertFalse(result["candidates"])
        (entry,) = result["withheld"]
        self.assertEqual(entry["state"], "blocked")
        self.assertEqual(entry["geometry_state"], "candidate")
        self.assertEqual([s["mirror_height_mm"] for s in entry["settings"]], [62.5, 75])
        for fields in [
            dict(id="another"),
            dict(status="review"),
            dict(revision="R0"),
            dict(geometry={"placementAllowed": True}),
            dict(interfaces={"motion": dict(kit["interfaces"]["motion"], hold=False)}),
            dict(assets=[self.asset]),
            dict(assets=[kit["assets"][0], dict(kit["assets"][1], sha256="1" * 64)]),
        ]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                records.validate(dict(kit, **fields))

    def test_preview_mesh_cannot_replace_a_step(self):
        self.assertTrue(
            records.filename(dict(self.asset, role="mesh", extension="glb")).endswith(".glb")
        )
        for role in ("step", "drawing", "evidence"):
            with self.subTest(role=role), self.assertRaises(ValueError):
                records.filename(dict(self.asset, role=role, extension="glb"))

    def test_invalid_motion_not_accepted(self):
        self.kit["interfaces"]["motion"] = {"mode": "indexed"}
        with self.assertRaises(ValueError):
            records.index(self.document)

    def test_purpose_prioritizes_without_discarding_alternatives(self):
        self.document["records"].append(dict(self.kit, id="kit-2"))
        self.priority["entries"]["kit-2"] = dict(
            tier=2, uses=1, designs=1, basis="fixture", purposes=["retro"]
        )
        self.write_library(self.base / "options")
        library.attach(self.base / "options")
        result = services.dispatch(
            "components", {"kind": "mount", "type": "kit", "purpose": "retro"}
        )
        self.assertEqual([x["id"] for x in result["entries"]], ["kit-2", "kit-1"])

    def test_read_audit_and_attach(self):
        self.assertIsNone(library.attached())
        revision, rows, priorities = library.read(self.root)
        self.assertEqual(
            (revision, rows, priorities),
            ("r1", {"kit-1": self.kit, "plate": self.part}, self.priority["entries"]),
        )
        report = dict(
            revision="r1", records=2, assets=1, bytes=len(self.body), manufacturing_released=False
        )
        self.assertEqual(library.audit(self.root), report)
        self.assertIsNone(library.attached())
        self.assertEqual(library.attach(self.root), dict(report, active=True))
        self.assertEqual(library.attached(), self.root)

    def test_failed_attach_preserves_active_library(self):
        library.attach(self.root)
        pointer = self.home / "library.path"
        before = pointer.read_bytes()
        bad = self.base / "invalid"
        self.write_library(bad).unlink()
        with self.assertRaises(ValueError):
            library.attach(bad)
        self.assertEqual(before, pointer.read_bytes())
        self.assertEqual(library.attached(), self.root)

    def test_bom_requires_closure_and_no_cycles(self):
        with self.assertRaises(ValueError):
            records.index(dict(self.document, records=[self.kit]))
        self.part["bom"] = [{"id": "kit-1", "quantity": 1}]
        with self.assertRaises(ValueError):
            records.index(self.document)

    def test_bom_positive_integer_quantities(self):
        for quantity in (True, 0, -1, 1.5, "2"):
            with self.subTest(quantity=quantity), self.assertRaises(ValueError):
                self.kit["bom"][0]["quantity"] = quantity
                records.index(self.document)

    def test_duplicate_records_bom_lines_and_assets(self):
        for rows in (
            [self.part, self.part],
            [dict(self.kit, bom=self.kit["bom"] * 2), self.part],
            [dict(self.kit, assets=[self.asset, self.asset]), self.part],
        ):
            with self.subTest(ids=[row["id"] for row in rows]), self.assertRaises(ValueError):
                records.index(dict(self.document, records=rows))

    def test_reject_malformed_asset_names_and_roles(self):
        for change in (
            dict(role="unknown"),
            dict(role="drawing"),
            dict(extension="../step"),
            dict(sha256="../" + "a" * 61),
            dict(sha256="A" * 64),
            dict(bytes=0),
            dict(bytes=True),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                records.filename(dict(self.asset, **change))
        drawing = dict(self.asset, role="drawing", extension="pdf")
        with self.assertRaises(ValueError):
            records.validate(dict(self.part, assets=[drawing]))

    def test_review_and_blocked_records_cannot_assert_release(self):
        for change in (
            dict(manufacturing_released=True),
            dict(status="blocked"),
            dict(interfaces={}),
            dict(assets=[]),
            dict(bom=[]),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                records.validate(dict(self.kit, **change))

    def test_reject_symlink_escape(self):
        for node in (
            self.file,
            self.root / "assets",
            self.root / "library.json",
            self.root / "priorities.json",
        ):
            with self.subTest(node=node.name):
                library.audit(self.root)  # Populate the snapshot before moving a manifest.
                outside = self.base / node.name
                directory = node.is_dir()
                node.rename(outside)
                try:
                    try:
                        node.symlink_to(outside, target_is_directory=directory)
                    except (OSError, NotImplementedError) as error:
                        self.skipTest(f"Cannot create symlinks: {error}")
                    with self.assertRaises(ValueError):
                        library.audit(self.root)
                finally:
                    if node.is_symlink():
                        node.unlink()
                    outside.rename(node)

    def test_audit_rechecks_size_and_digest_after_success(self):
        library.audit(self.root)
        for content in (self.body[:-1], b"X" + self.body[1:]):
            self.file.write_bytes(content)
            with self.subTest(size=len(content)), self.assertRaises(ValueError):
                library.audit(self.root)

    def test_shared_asset_is_counted_once_and_sizes_must_agree(self):
        for size in (len(self.body), len(self.body) + 1):
            self.part["assets"] = [dict(self.asset, bytes=size)]
            root = self.base / str(size)
            self.write_library(root)
            if size == len(self.body):
                self.assertEqual(library.audit(root)["assets"], 1)
            else:
                with self.assertRaises(ValueError):
                    library.audit(root)

    def test_priority_manifest_is_optional(self):
        (self.root / "priorities.json").unlink()
        self.assertEqual(library.read(self.root)[2], {})
        self.assertEqual(library.audit(self.root)["records"], 2)

    def test_priority_manifest_must_match_revision_and_known_records(self):
        entry = self.priority["entries"]["kit-1"]
        for i, change in enumerate(
            (
                dict(revision="r2"),
                dict(entries={"absent": entry}),
                dict(entries={"kit-1": dict(entry, designs=5)}),
            )
        ):
            root = self.base / f"variant-{i}"
            self.write_library(root)
            (root / "priorities.json").write_text(
                json.dumps(dict(self.priority, **change)), encoding="utf-8"
            )
            with self.subTest(change=change), self.assertRaises(ValueError):
                library.read(root)
