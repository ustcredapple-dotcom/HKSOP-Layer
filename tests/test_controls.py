"""Physical reservations and re-insertion of actual controls, independent of OCCT."""

import unittest
from copy import deepcopy
from pathlib import Path

from hksop.design.layout import svg
from hksop.language import core
from hksop.library import controls, review
from hksop.tools import run


def scene(name="original-controls"):
    p = Path(__file__).resolve().parents[1] / "docs/examples" / (name + ".json")
    return core.loads(p.read_text())


def candidate(request):
    w = run("layout", request)["wishes"]["M"]
    return review.document(w, "fixture", dict(file=review.STEP, sha256="0" * 64, bytes=1))


class ReturnReview(unittest.TestCase):
    def test_on_grid_kit_is_kept(self):
        r = run("layout", dict(scene("standard-mirror"), adjustments={"*": {}}))
        self.assertEqual(r["state"], "pass")
        self.assertEqual(r["kept_standard"], ["M"])
        self.assertEqual(r["wishes"], {})

    def test_no_old_fallback_for_an_incompatible_datum(self):
        d = scene("adjustable-mirror")
        r = run("layout", d)
        self.assertEqual(r["wishes"]["M"]["format"], controls.WISH)
        self.assertEqual(r["mounts"]["M"]["state"], "unknown")
        self.assertNotIn("SlideX7", core.dumps(r))
        self.assertNotIn("M", r.get("placement", {}).get("stations", {}))
        self.assertEqual(r["mounts"]["M"]["settings"], dict(x=-4.25, y=0, yaw=2.5, pitch=-1.5))

    def test_reservations_match_real_feet_and_cannot_be_released(self):
        d = scene()
        orig = deepcopy(d)
        pending = run("layout", d)
        doc = candidate(d)
        r = run("layout", dict(d, modules=[doc]))
        self.assertEqual(d, orig)
        self.assertEqual(r["state"], "unknown")
        self.assertEqual(pending["wishes"], r["wishes"])
        self.assertIn("BLOCKED", svg(r))
        self.assertEqual(r["routes"], pending["routes"])
        m = r["mounts"]["M"]
        self.assertFalse(m["installed"] or m["placement_allowed"] or r["manufacturing_released"])
        self.assertTrue(m["review_returned"])
        self.assertEqual([v["id"] for v in m["blocks"]], [controls.LX, controls.C0, controls.UP])
        pos = r["placement"]["stations"]["M"]
        self.assertEqual(pos["mount"]["state"], "review_blocked")
        self.assertEqual(
            sorted(pos["holes_mm"]), [[x, y] for x in (137.5, 162.5) for y in (112.5, 137.5)]
        )
        self.assertEqual(m["center_mm"], [145.75, 125, 87.5])

    def test_wrong_height_is_reported_without_changing_target(self):
        src = scene()
        src["placement"]["height_mm"] -= 25
        src["port_heights_mm"]["O"] -= 25
        r = run("layout", dict(src, modules=[candidate(src)]))
        self.assertEqual(r["mounts"]["M"]["height_error_mm"], 25)
        self.assertEqual(r["wishes"]["M"]["target_mm"][2], 62.5)
        self.assertEqual(r["placement"]["stations"]["M"]["height_mm"], 62.5)

    def test_the_other_site_of_a_reverse_installation_must_be_free(self):
        d = scene()
        del d["port_heights_mm"]
        d["nodes"][0]["center_mm"] = [45.75, 225]
        d["nodes"][2]["center_mm"] = [245.75, 225]
        d["placement"]["height_mm"] = 62.5
        r = run("layout", d)
        self.assertTrue(r["mounts"]["M"]["adjacent_holes_available"])
        d["placement"]["occupied_holes_mm"] = [[125, 112.5]]
        r = run("layout", d)
        self.assertFalse(r["mounts"]["M"]["adjacent_holes_available"])
        self.assertEqual(r["state"], "fail")

    def test_bad_binding_or_an_edited_claim_cannot_be_reused(self):
        d = scene()
        doc = candidate(d)
        for wrong in (
            [doc, doc],
            [dict(doc, placement_allowed=True)],
            [dict(doc, manufacturing_released=True)],
            [dict(doc, wish_sha256="b" * 64)],
        ):
            with self.assertRaises(ValueError):
                run("layout", dict(d, modules=wrong))
        d["margin_mm"] = 1
        with self.assertRaisesRegex(ValueError, "Stale"):
            run("layout", dict(d, modules=[doc]))
