"""Release integrity of a checkout, independent of the installation location."""

import json
import re
import unittest
from pathlib import Path

import hksop_library

import hksop
from hksop.library.models import MODELS
from hksop.tools import run

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/hksop-optics"


def load(file):
    return json.loads(file.read_text(encoding="utf-8"))


class Distribution(unittest.TestCase):
    def test_single_plugin(self):
        (item,) = load(ROOT / ".agents/plugins/marketplace.json")["plugins"]
        manifest = load(PLUGIN / "plugin.json")
        self.assertEqual(ROOT / item["source"]["path"], PLUGIN)
        self.assertEqual(item["name"], manifest["name"])
        self.assertEqual(manifest["version"], hksop.__version__)
        (server,) = load(PLUGIN / "mcp.json")["mcpServers"].values()
        self.assertEqual(server["type"], "stdio")
        self.assertEqual(server["args"][-3:], ["-m", "hksop", "mcp"])
        self.assertEqual(server["cwd"], "./")
        self.assertTrue((PLUGIN / "skills/optical-design/SKILL.md").is_file())

    def test_catalog_and_query_are_complete(self):
        data = load(Path(hksop_library.__file__).with_name("lbtek.json"))
        self.assertEqual(len(data["parts"]), 92)
        self.assertEqual(sum("proxy_sku" in x for x in data["parts"].values()), 3)
        declared = {(m.ID, k) for m in MODELS.values() for k in m.OPS}
        discovered = {(x["model"], x["operation"]) for x in run("query", {})["operations"]}
        self.assertEqual(declared, discovered)

    def test_no_unexercised_examples(self):
        actions = {
            "fiber": "propose",
            "steering": "search",
            "drift": "diagnose",
            "double_pass": "tune",
            "spot": "joint",
            "polarizer": "trace",
            "coupling": "align",
            "adjustable": "layout",
        }
        self.assertEqual({x.stem for x in (PLUGIN / "hksop/examples").glob("*")}, set(actions))
        for name, action in actions.items():
            with self.subTest(name=name):
                sample = run("example", {"name": name})
                self.assertEqual(sample["action"], action)
                result = run(**sample)
                self.assertIs(result["manufacturing_released"], False)
                if name == "fiber":
                    self.assertEqual(result["rank"], 3)
                    self.assertEqual((result["state"], result["nominal"]), ("unknown", "pass"))
                    self.assertAlmostEqual(result["output_mw"]["C"], 80 / 3)
                elif name == "double_pass":
                    self.assertEqual(result["state"], "pass")
                    self.assertEqual(
                        result["mapping"]["fields"]["O.freqShift"]["range"], [150, 170]
                    )
                elif name == "spot":
                    self.assertEqual(result["state"], "pass")
                    self.assertEqual(result["corners"], 4)
                elif name == "polarizer":
                    self.assertAlmostEqual(result["outputs"]["T"]["power"], 60)
                    self.assertAlmostEqual(result["outputs"]["R"]["power"], 30)
                elif name == "coupling":
                    self.assertEqual(result["minimum_count"], 2)
                    self.assertEqual(result["replayed_corners"], 16)
                elif name == "adjustable":
                    self.assertEqual(result["state"], "unknown")
                    self.assertEqual(set(result["wishes"]), {"M", "L"})
                    self.assertEqual(result["placement"]["holes"], 8)
                elif name == "steering":
                    self.assertEqual(result["state"], "pass")
                    self.assertEqual(list(result["tried"][-1]["witness"].values()), [4])
                else:
                    self.assertEqual(result["robust"]["state"], "fail")
                    self.assertAlmostEqual(float(result["fields"]["head.dx"]["locked"][1]), 2.3)

    def test_reference_links(self):
        for md in [ROOT / "README.md", ROOT / "README.zh-CN.md", *PLUGIN.rglob("*.md")]:
            for target in re.findall(r"\]\(([^)]+)\)", md.read_text(encoding="utf-8")):
                if target.startswith(("https://", "#")):
                    continue
                path = (md.parent / target.split("#")[0]).resolve()
                self.assertTrue(path.is_relative_to(ROOT) and path.exists(), (md, target))
