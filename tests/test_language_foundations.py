"""Keep the executable illustrations and the published mapping index in sync."""

import re
import subprocess
import sys
import unittest
from pathlib import Path

from hksop.library.models import MODELS

LANGUAGE = Path(__file__).resolve().parents[1] / "plugins/hksop-optics/hksop/language"


class LanguageFoundations(unittest.TestCase):
    def test_finite_relations(self):
        # Exercise the same standalone script a reader downloads, without a plugin install.
        subprocess.run(
            [sys.executable, "-I", "-B", str(LANGUAGE / "formal/finite.py")],
            check=True,
            stdout=subprocess.DEVNULL,
        )

    def test_optical_dictionary_covers_registry(self):
        text = (LANGUAGE / "maps.zh-CN.md").read_text(encoding="utf-8")
        indexed = set(re.findall(r"`([^\n`]+)`", text))
        for model in MODELS.values():
            with self.subTest(model=model.ID):
                self.assertIn(model.ID, indexed)
                self.assertFalse(set(model.OPS) - indexed)
