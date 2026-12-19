"""Replay a complete proposal independently and reject changed review bundles."""

import csv
import os
import subprocess
import sys
import unittest
from copy import deepcopy
from fractions import Fraction as Q
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from xml.etree import ElementTree

from hksop.delivery import issue, render, verify
from hksop.design.document import Design
from hksop.design.synthesis import propose
from hksop.language import core

PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "hksop-optics"
BASE = {"request.json", "result.json", "manifest.json"}


class DeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.request = core.loads((PLUGIN / "hksop/examples/fiber.json").read_text(encoding="utf-8"))
        cls.result = propose(cls.request)

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "out"

    def test_proposal_round_trip(self):
        original = deepcopy(self.result)
        files = render("propose", self.request, self.result)
        self.assertEqual(self.result, original)
        self.assertEqual(set(files), BASE | {"logic.svg", "board.svg", "bom.csv"})
        self.assertTrue(ElementTree.fromstring(files["board.svg"]).tag.endswith("svg"))
        rows = list(csv.DictReader(StringIO(files["bom.csv"].decode("utf-8-sig"))))
        self.assertIn("PBS24-399", {r["sku"] for r in rows})
        db = Design.from_dict(core.loads(files["result.json"].decode())["design"])
        self.assertEqual(db.rev, self.result["design"]["rev"])
        self.assertEqual(len(rows), len(db.view("parts")))
        receipt = issue(self.root, "propose", self.request, self.result)
        self.assertEqual(receipt["files"], sorted(files))
        self.assertFalse(receipt["verified"])
        self.assertFalse(receipt["manufacturing_released"])
        run = Mock(side_effect=lambda action, request: propose(request))
        report = verify(self.root, run)
        run.assert_called_once_with("propose", self.request)
        self.assertTrue(report["verified"] and report["recomputed"])
        self.assertFalse(report["manufacturing_released"])
        self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir()}, files)

    def test_other_process_different_hash_seed(self):
        issue(self.root, "propose", self.request, self.result)
        code = """
import sys
from hksop.delivery import verify
from hksop.design.synthesis import propose
report = verify(sys.argv[1], lambda action, data: propose(data))
assert report["verified"]
"""
        for seed in ("123", "987"):
            env = dict(os.environ, PYTHONPATH=str(PLUGIN), PYTHONHASHSEED=seed)
            subprocess.run(
                [sys.executable, "-B", "-c", code, str(self.root)],
                cwd=self.root.parent,
                env=env,
                timeout=30,
                check=True,
            )

    def test_generic_result_preserves_exact_requests_and_order(self):
        request = {"z": Q(1, 3), "a": 0.125}
        result = {"values": list(request.values()), "state": "unknown"}
        issue(self.root, "compute", request, result)
        self.assertEqual({p.name for p in self.root.iterdir()}, BASE)
        replay = verify(
            self.root, lambda action, data: {"state": "unknown", "values": list(data.values())}
        )
        self.assertTrue(replay["verified"])
        self.assertFalse(replay["manufacturing_released"])

    def test_unsatisfied_design_has_no_board(self):
        request = deepcopy(self.request)
        request["requirements"]["coupling_efficiency"] = Q(1, 2)
        result = propose(request)
        self.assertEqual(result["state"], "fail")
        self.assertEqual(set(render("propose", request, result)), BASE)

    def test_forgery_with_a_consistent_manifest(self):
        forged = deepcopy(self.result)
        forged["output_mw"]["A"] = 500
        issue(self.root, "propose", self.request, forged)
        with self.assertRaisesRegex(ValueError, "result.json"):
            verify(self.root, lambda action, req: propose(req))

    def test_manifest_names_untrusted_and_unexpected_files_rejected(self):
        issue(self.root, "compute", {}, {})
        run = Mock()
        manifest = self.root / "manifest.json"
        saved = manifest.read_bytes()
        meta = core.loads(saved.decode())
        meta["files"]["../outside"] = "0" * 64
        manifest.write_text(core.dumps(meta) + "\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            verify(self.root, run)
        manifest.write_bytes(saved)
        extra = self.root / "extra"
        extra.write_text("x", encoding="utf-8")
        with self.assertRaises(ValueError):
            verify(self.root, run)
        extra.unlink()
        (self.root / "request.json").write_bytes(b"{}")
        with self.assertRaises(ValueError):
            verify(self.root, run)
        run.assert_not_called()

    def test_no_merge_symlinks_or_unsafe_paths(self):
        issue(self.root, "compute", {}, {})
        with self.assertRaises(FileExistsError):
            issue(self.root, "compute", {"new": True}, {})
        with self.assertRaises(ValueError):
            issue(self.root.parent / "other", "../escape", {}, {})
        self.assertFalse((self.root.parent / "other").exists())
        link = self.root.parent / "link"
        try:
            link.symlink_to(self.root, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        with self.assertRaises(ValueError):
            verify(link, lambda *_: {})
        target = self.root / "result.json"
        saved = self.root.parent / "external"
        target.rename(saved)
        target.symlink_to(saved)
        with self.assertRaises(ValueError):
            verify(self.root, lambda *_: {})

    def test_spreadsheet_formula_and_line_breaks(self):
        result = deepcopy(self.result)
        row = result["design"]["views"]["parts"]["payload"][0]
        row.update(
            instance=" \t=1+1",
            sku="+1",
            proxy="\r-2",
            kind="＠payload",
            source='\u200b@run,"x"\n=3',
        )
        raw = render("propose", self.request, result)["bom.csv"]
        first = next(csv.DictReader(StringIO(raw.decode("utf-8-sig"))))
        for key in ("instance", "sku", "proxy", "kind", "source"):
            self.assertTrue(first[key].startswith("'"))
            self.assertNotIn("\n", first[key])

    def test_release_claim_is_rejected(self):
        with self.assertRaises(ValueError):
            render("compute", {}, {"manufacturing_released": True})


if __name__ == "__main__":
    unittest.main()
