"""Synthetic, record-local translation evidence. No installed library is needed."""

import hashlib
import json
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from hksop.storage.library import grid_evidence


class GridEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder = self.root / "assets"
        self.folder.mkdir()
        self.motion = dict(
            axis="translation",
            mount="post",
            mode="continuous",
            hold=False,
            live=False,
            range=[0, 6],
        )
        self.report = dict(
            units="mm",
            grid=dict(step=10.25, positive=[0, 6], negative_from_next=[4.25, 10.25]),
            nominalUpper180SymmetricDiffMm3=0,
            sampleInterferences=[
                dict(sign=s, d=d, intersectionVolumeMm3={"a/b": 0}, issues=[])
                for s in (-1, 1)
                for d in (0, 6)
            ],
        )
        self.model = self.asset(b"reference", "reference", "step")
        self.pose = dict(
            direction=-1,
            valid=True,
            gridX=10.25,
            travel=4,
            mountX=6.25,
            sha256=self.model["sha256"],
        )

    def asset(self, content, role="evidence", extension="json"):
        if not isinstance(content, bytes):
            content = json.dumps(content).encode()
        digest = hashlib.sha256(content).hexdigest()
        (self.folder / (digest + "." + extension)).write_bytes(content)
        return dict(role=role, extension=extension, sha256=digest, bytes=len(content))

    def row(self):
        return dict(
            status="review",
            interfaces={"motion": self.motion},
            assets=[self.model, self.asset([self.pose]), self.asset(self.report)],
        )

    def assert_forward_only(self, row):
        result = grid_evidence(self.root, row)
        self.assertEqual(result["positive_mm"], [0, 6])
        self.assertIs(result["reversible"], False)
        self.assertIsNone(result["negative_from_next_mm"])
        self.assertIsNone(result["orientation_sha256"])

    def test_exact_reverse_range_and_provenance(self):
        row = self.row()
        row["assets"].append(self.asset({"unrelated": True}))
        result = grid_evidence(self.root, row)
        self.assertEqual(
            result,
            dict(
                pitch_mm=Fraction(41, 4),
                positive_mm=[0, 6],
                negative_from_next_mm=[Fraction(17, 4), Fraction(41, 4)],
                evidence_sha256=row["assets"][2]["sha256"],
                orientation_sha256=row["assets"][1]["sha256"],
                reversible=True,
            ),
        )
        row["assets"].reverse()
        self.assertEqual(grid_evidence(self.root, row), result)

    def test_no_inference_from_motion_or_unreferenced_files(self):
        row = self.row()
        self.assertIsNone(grid_evidence(self.root, dict(row, assets=[])))
        self.assertIsNone(grid_evidence(self.root, dict(row, status="blocked")))
        for change in (
            dict(axis="yaw"),
            dict(mode="indexed"),
            dict(hold=True),
            dict(mount="board"),
            dict(range=[0, 5]),
        ):
            with self.subTest(change):
                spec = {**self.motion, **change}
                self.assertIsNone(grid_evidence(self.root, dict(row, interfaces={"motion": spec})))

    def test_reject_bad_or_ambiguous_grid(self):
        row = self.row()
        row["assets"].append(self.asset(dict(self.report, revision=2)))
        self.assertIsNone(grid_evidence(self.root, row))
        for change in (
            dict(step=0),
            dict(step=True),
            dict(positive=[False, 6]),
            dict(positive=[6, 0]),
            dict(positive=[0, 8]),
        ):
            with self.subTest(change):
                self.report["grid"] = dict(step=10.25, positive=[0, 6]) | change
                self.assertIsNone(grid_evidence(self.root, self.row()))
        self.report["grid"] = dict(step=10.25, positive=[0, 6])
        self.report["units"] = "cm"
        self.assertIsNone(grid_evidence(self.root, self.row()))

    def test_no_reverse_without_symmetric_mount_and_matching_negative_pose(self):
        row = self.row()
        self.assert_forward_only(dict(row, assets=row["assets"][1:]))
        self.assert_forward_only(dict(row, assets=[self.model, row["assets"][2]]))
        for change in (
            dict(direction=1),
            dict(valid=False),
            dict(valid=1),
            dict(gridX=10),
            dict(travel=8, mountX=2.25),
            dict(mountX=6.5),
            dict(sha256="unknown"),
        ):
            with self.subTest(change):
                bad = self.asset([dict(self.pose, **change)])
                self.assert_forward_only(dict(row, assets=[self.model, bad, row["assets"][2]]))
        for value in (0.001, False, None):
            self.report["nominalUpper180SymmetricDiffMm3"] = value
            self.assert_forward_only(self.row())
        self.report["nominalUpper180SymmetricDiffMm3"] = 0
        self.report["grid"]["negative_from_next"] = [4, 10.25]
        self.assert_forward_only(self.row())

    def test_reverse_sweep_cannot_ignore_collisions_or_missing_endpoints(self):
        samples = self.report["sampleInterferences"]
        samples[0]["issues"] = ["obstruction"]
        self.assert_forward_only(self.row())
        samples[0]["issues"] = []
        samples[0]["intersectionVolumeMm3"]["a/b"] = 0.01
        self.assert_forward_only(self.row())
        samples.pop(0)
        self.assert_forward_only(self.row())
        samples[-1]["issues"] = ["forward collision"]
        self.assertIsNone(grid_evidence(self.root, self.row()))

    def test_missing_clearance_report_or_model(self):
        row = self.row()
        (self.folder / (self.model["sha256"] + ".step")).unlink()
        self.assert_forward_only(row)
        del self.report["sampleInterferences"]
        self.assertIsNone(grid_evidence(self.root, self.row()))

    def test_corruption_and_size_limits(self):
        row = self.row()
        ref = row["assets"][2]
        path = self.folder / (ref["sha256"] + ".json")
        good = path.read_bytes()
        path.write_bytes(good.replace(b" ", b"\t"))
        self.assertIsNone(grid_evidence(self.root, row))
        path.write_bytes(good)
        ref["bytes"] += 1
        self.assertIsNone(grid_evidence(self.root, row))
        for data in (good + b" " * 65536, b"{", b"\xff"):
            row["assets"][2] = self.asset(data)
            self.assertIsNone(grid_evidence(self.root, row))

    def test_conflicting_reverse_references_are_order_independent(self):
        row = self.row()
        row["assets"].append(self.asset([dict(self.pose, valid=False)]))
        self.assert_forward_only(row)
        row["assets"].reverse()
        self.assert_forward_only(row)

    def test_no_links_or_paths_from_evidence(self):
        row = self.row()
        ref = row["assets"][2]
        path = self.folder / (ref["sha256"] + ".json")
        copy = path.rename(self.root / "elsewhere")
        path.symlink_to(copy)
        self.assertIsNone(grid_evidence(self.root, row))
        path.unlink()
        copy.rename(path)
        folder = self.folder.rename(self.root / "renamed")
        self.folder.symlink_to(folder, target_is_directory=True)
        self.assertIsNone(grid_evidence(self.root, row))
