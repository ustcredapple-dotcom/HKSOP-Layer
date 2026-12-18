"""End-to-end checks of isolated preference storage and the published reference documents."""

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hksop import services
from hksop.storage import library

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/hksop-optics"


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.base / "first"
        self.enterContext(patch.dict(os.environ, HKSOP_HOME=str(self.home)))
        os.environ.pop("HKSOP_LIBRARY", None)

    @staticmethod
    def answer(**overrides):
        return services.dispatch(
            "feedback",
            {
                "conversation_id": "visit-1",
                "form_id": "decision-1",
                "expected_revision": 0,
                "items": [{"target": {"id": "BDM2-UVA"}, "evidence": "explicit"}],
                **overrides,
            },
        )

    def test_first_read_is_private_and_side_effect_free(self):
        first = services.dispatch("interview", {})
        self.assertEqual(first["stage"], "first")
        self.assertTrue(first["questions"])
        self.assertEqual(services.dispatch("components", {})["state"], "unconfigured")
        self.assertFalse(self.home.exists())

    def test_change_flows_into_markdown_and_ranking(self):
        request = dict(kind="mirror", wavelength_nm=399)
        self.answer()
        self.assertEqual(services.dispatch("recommend", request)["sku_order"][0], "BDM2-UVA")
        self.assertNotIn(
            "BDM2-UVA",
            services.dispatch("recommend", dict(request, wavelength_nm=852))["sku_order"],
        )
        second = services.dispatch("interview", {"conversation_id": "visit-2"})
        self.assertEqual(second["stage"], "second")
        item = dict(target={"id": "BDM2-UVA"}, action="avoid", evidence="explicit")
        self.answer(
            conversation_id="visit-2", form_id="correction", items=[item], expected_revision=1
        )
        self.assertEqual(services.dispatch("recommend", request)["sku_order"][-1], "BDM2-UVA")
        text = (self.home / "PREFERENCES.md").read_text(encoding="utf-8")
        self.assertIn("降低排序", text)
        self.assertNotIn("visit-1", (self.home / "preferences.json").read_text(encoding="utf-8"))
        with patch.dict(os.environ, HKSOP_HOME=str(self.base / "second")):
            self.assertEqual(services.dispatch("interview", {})["revision"], 0)

    def test_concurrent_answer_and_retry(self):
        first = self.answer()
        with self.assertRaises(ValueError):
            self.answer(form_id="different")
        (self.home / "PREFERENCES.md").unlink()
        self.assertEqual(self.answer(), first)
        self.assertTrue((self.home / "PREFERENCES.md").exists())

    def test_no_path_or_raw_chat_argument(self):
        with self.assertRaises(ValueError):
            self.answer(transcript="private")
        with self.assertRaises(ValueError):
            services.dispatch("components", {"path": "/tmp"})
        self.assertFalse(self.home.exists())

    def test_intake_examples_are_valid(self):
        guide = (PLUGIN / "hksop/standards/intake.md").read_text(encoding="utf-8")
        catalog, motion, priorities = [
            json.loads(b) for b in re.findall(r"```json\n(.*?)\n```", guide, re.S)
        ]
        catalog["records"][0]["interfaces"]["motion"] = motion
        for name, doc in [("library", catalog), ("priorities", priorities)]:
            (self.base / (name + ".json")).write_text(json.dumps(doc), encoding="utf-8")
        self.assertEqual(library.audit(self.base)["records"], 1)

    def test_first_form_in_guide(self):
        guide = (PLUGIN / "hksop/standards/preferences.md").read_text(encoding="utf-8")
        form = json.loads(re.search(r"```json\n(.*?)\n```", guide, re.S).group(1))
        self.assertEqual(services.dispatch("feedback", form)["revision"], 1)
