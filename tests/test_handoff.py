"""Neither a good first station nor a bad one can suppress another station."""

import os
import unittest
from base64 import b64decode
from copy import deepcopy
from importlib.resources import files
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from hksop import delivery, services
from hksop.language import core
from hksop.library import controls, handoff
from hksop.mcp import Results
from hksop.realization import pipeline, render
from hksop.tools import run

ROOT = Path(__file__).parents[1] / "docs/examples"


def example(name):
    return core.loads((ROOT / (name + ".json")).read_text())


class Automatic(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        env = os.environ.copy()
        env.pop("HKSOP_LIBRARY", None)
        env["HKSOP_HOME"] = str(self.root)
        self.enterContext(patch.dict(os.environ, env, clear=True))

    def test_stock_is_checked_before_custom_including_a_different_diameter(self):
        src = example("standard-mirror")
        src["placement"]["stations"]["M"]["record"] = "adjustable-05-45"
        with patch("hksop.handoff._invoke", side_effect=AssertionError("Unexpected work")):
            for d in (src, dict(src, adjustments={"*": {}})):
                result = run("layout", d)
                self.assertEqual(result["state"], "pass")
                self.assertEqual(result["handoff"]["standard"], ["M"])
                self.assertEqual(result["handoff"]["requested"], 0)

    def test_implicit_work_order_uses_only_original_controls(self):
        src = example("original-controls")
        src.pop("adjustments")
        original = deepcopy(src)
        result = run("layout", src)
        self.assertEqual(src, original)
        job = result["handoff"]["jobs"]["M"]
        self.assertEqual(job["controls"], [controls.LX, controls.C0, controls.UP])
        self.assertEqual(job["settings"], dict(x=-4.25, y=0, yaw=2.5, pitch=-1.5))
        self.assertEqual(job["state"], "model_unavailable")
        self.assertFalse(job["installed"] or result["manufacturing_released"])
        self.assertEqual(set(result.artifacts), {handoff.QUEUE, handoff.ANSWER})

    def test_partial_explicit_request_does_not_hide_missing_camera(self):
        src = example("original-controls")
        src["nodes"].append(dict(id="Sensor", kind="camera"))
        result = run("layout", src)
        ledger = result["handoff"]
        self.assertEqual(ledger["requested"], 2)
        self.assertEqual(ledger["acknowledged"], 2)
        self.assertEqual(ledger["jobs"]["Sensor"]["state"], "needs_design")
        self.assertEqual(ledger["jobs"]["M"]["controls"], [controls.LX, controls.C0, controls.UP])
        self.assertNotEqual(result["state"], "pass")

    def test_invalid_binding_does_not_pass_or_discard_good_neighbor(self):
        src = example("standard-mirror")
        src["nodes"].append(dict(id="Detector", kind="camera", center_mm=[170, 150]))
        result = run("layout", src)
        self.assertEqual(result["handoff"]["standard"], ["M"])
        self.assertEqual(result["handoff"]["unresolved"], ["Detector"])
        src["placement"]["stations"]["M"]["motorized"] = 1
        result = run("layout", src)
        self.assertEqual(result["state"], "fail")
        self.assertEqual(result["handoff"]["unresolved"], ["Detector", "M"])

    def test_absent_creator_is_not_a_receipt(self):
        with patch("hksop.handoff._invoke", side_effect=FileNotFoundError("Creator")):
            r = run("assemble", example("assembly"))
        self.assertEqual(r["handoff"]["undelivered"], ["Detector", "Fold"])
        self.assertEqual(r["handoff"]["acknowledged"], 0)
        self.assertEqual(set(r.artifacts), {handoff.QUEUE})
        self.assertEqual(r["handoff"]["state"], "incomplete")
        d = self.root / "work"
        delivery.issue(d, "assemble", example("assembly"), r)
        with self.assertRaises(ValueError):
            delivery.verify(d, run)

    def test_board_rotation_and_unknown_endpoint(self):
        src = example("assembly")
        src["beams"].append({"from": "O", "to": "unlisted", "end_mm": [190, 465, 100]})
        r = run("assemble", src)
        self.assertEqual(r["handoff"]["unresolved"], ["Detector", "Fold", "unlisted"])
        self.assertEqual(r["wishes"]["Fold"]["target_mm"], [145.75, 125, 87.5])
        self.assertEqual(
            r["handoff"]["jobs"]["Fold"]["settings"], dict(x=-4.25, y=0, yaw=2.5, pitch=-1.5)
        )
        self.assertNotIn("I", r["components"])
        self.assertNotIn("O", r["components"])
        src["ports"]["Fold"] = [1, 1, 1]
        with self.assertRaises(ValueError):
            run("assemble", src)

    def test_incompatible_repeated_visit_and_oversized_insert(self):
        src = example("assembly")
        src["stations"]["Fold"]["diameter_mm"] = 50.8
        r = run("assemble", src)
        self.assertIn("25.4", r["handoff"]["jobs"]["Fold"]["reason"])
        src["stations"]["Fold"]["diameter_mm"] = 25.4
        src["beams"].append({"from": "Fold", "to": "I"})
        r = run("assemble", src)
        self.assertIn("consistent front normal", r["handoff"]["jobs"]["Fold"]["reason"])
        src["beams"].append({"from": "O", "to": "Fold"})
        r = run("assemble", src)
        self.assertEqual(
            r["handoff"]["jobs"]["Fold"]["controls"], [controls.LX, controls.C0, controls.UP]
        )

    def test_manifest_rehash_cannot_erase_a_station(self):
        src = example("assembly")
        r = run("assemble", src)
        d = self.root / "bundle"
        delivery.issue(d, "assemble", src, r)
        replay = delivery.verify(d, run)
        self.assertTrue(replay["verified"])
        self.assertEqual(replay["unresolved"], ["Detector", "Fold"])
        f = d / handoff.ANSWER
        doc = core.loads(f.read_text())
        doc["jobs"].pop("Detector")
        f.write_text(core.dumps(doc) + "\n")
        payload = {p.name: p.read_bytes() for p in d.iterdir() if p.name != "manifest.json"}
        (d / "manifest.json").write_bytes(delivery._manifest("assemble", payload))
        with self.assertRaises(ValueError):
            delivery.verify(d, run)

    def test_mcp_exposes_a_read_only_receipt(self):
        session = Results()
        data = session.invoke("assemble", example("assembly"))
        result = session.get(data["result_id"])
        self.assertEqual(result["handoff"]["acknowledged"], 2)
        args = dict(id=result["bundle_id"], name=handoff.ANSWER)
        raw = session.invoke("read_artifact", args)
        doc = core.loads(b64decode(raw["base64"]).decode())
        self.assertEqual(set(doc["jobs"]), {"Fold", "Detector"})
        with self.assertRaises(ValueError):
            session.invoke("read_artifact", dict(args, name="../" + handoff.ANSWER))
        for tmp, _ in session.bundles.runs.values():
            tmp.cleanup()

    def test_realize_scans_after_first_failure(self):
        src = core.loads(files("hksop.realization").joinpath("relay.json").read_text())
        src["placement"]["stations"] = {"L1": dict(record="no-such-lens")}
        folder = self.root / "machine"
        result = pipeline.build(src, folder)
        self.assertEqual(result["handoff"]["unresolved"], ["L1", "L2"])
        self.assertEqual(result["handoff"]["acknowledged"], 2)
        self.assertIn(handoff.ANSWER, result["files"])
        self.assertNotIn("03-assembly.step", result["files"])

    def test_envelope_study_is_not_an_assembly(self):
        req = dict(
            board_mm=[100, 100],
            nodes=[dict(id="D", kind="camera", size_mm=[5, 5], center_mm=[50, 50])],
            edges=[],
        )
        r = run("layout", req)
        self.assertEqual(r["physical_state"], "unknown")
        self.assertEqual(r["handoff"]["unresolved"], ["D"])

    def test_unserved_mechanical_search_is_a_real_order(self):
        r = services.dispatch("adjustment", dict(requirements=dict(axis="pitch", value=45)))
        self.assertEqual(r["handoff"]["acknowledged"], 1)
        self.assertIn("preset", r["handoff"]["jobs"])
        self.assertEqual(
            r["assembly"]["wishes"]["preset"]["station_spec"]["intent"]["requirements"]["value"], 45
        )

    def test_empty_module_list_is_a_real_request(self):
        request = example("pair-design")
        for extra in ({}, {"modules": []}):
            result = run("module_layout", {**request, **extra})
            self.assertEqual(result["handoff"]["acknowledged"], 1)
            self.assertEqual(result["handoff"]["unresolved"], ["SteeringPair"])
            self.assertFalse(result["manufacturing_released"])

    def test_missing_candidates_do_not_drop_the_target(self):
        src = example("assembly")
        fold = src["stations"]["Fold"]
        fold.update(record="unavailable", candidates=["alternate", "unavailable"])
        r = run("assemble", src)
        self.assertEqual(
            {v["record"] for v in r["stock_trials"]["Fold"]}, {"unavailable", "alternate"}
        )
        self.assertEqual(
            r["handoff"]["jobs"]["Fold"]["controls"], [controls.LX, controls.C0, controls.UP]
        )
        fold.update(candidates="any")
        with self.assertRaises(ValueError):
            run("assemble", src)

    @unittest.skipUnless(find_spec("OCP"), "Requires the CAD extra")
    def test_model_replay_rebuilds_even_with_missing_payload(self):
        src = example("assembly")
        src["boards"]["Bench"]["size_mm"] = [75, 75, 12]
        src["stations"].pop("Fold")
        src["beams"] = [{"from": "I", "to": "Detector"}]
        model = self.root / "model"
        bundle = self.root / "bundle"
        result = run("assemble", src)
        delivery.issue(bundle, "assemble", src, result)
        render.build(src, result, model)
        self.assertFalse(delivery.verify(bundle, run)["model_checked"])
        replay = delivery.verify(
            bundle, run, inspect_model=lambda req, r: render.verify(req, r, model)
        )
        self.assertTrue(replay["model_checked"])
        self.assertEqual(replay["model"]["missing"], ["Detector"])
        self.assertEqual(replay["model"]["instances"], 1)
        for name in ("registration.json", "view.html", "assembly.step"):
            path = model / name
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            with self.assertRaises(ValueError):
                render.verify(src, result, model)
            path.write_bytes(original)
