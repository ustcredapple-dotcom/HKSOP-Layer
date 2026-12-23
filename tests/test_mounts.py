"""The original placement is the source of truth throughout a Creator handoff."""

import unittest
from copy import deepcopy
from pathlib import Path

from hksop.design import adjustments as mount_design
from hksop.design.layout import layout, svg
from hksop.language import core, matrix
from hksop.library import module, mounts
from hksop.realization import mounts as physical
from hksop.tools import run as tool_run


def run(action, request):
    # Reproduce the original v1 archive, including its historical reservation.
    if action == "layout":
        return mount_design.run(core.loads(core.dumps(request)), layout, replay=True)
    return tool_run(action, request)


def example(name="adjustable-mirror"):
    return core.loads((Path(__file__).parents[1] / "docs/examples" / (name + ".json")).read_text())


def nominal(wish):
    """Math-only package. Geometry is checked independently by the CAD job."""
    r = mounts.legacy_recipe(wish)
    doc = matrix.document(r["mapping"])
    doc["meta"].update(
        module=dict(format=module.FORMAT, id=doc["id"], revision="1", evidence="nominal"),
        layout=r["layout"],
        manufacturing_released=False,
        step=dict(file="module.step", bytes=1, sha256="a" * 64),
    )
    return dict(document=doc, models=[])


class Handoff(unittest.TestCase):
    def test_archived_nominal_cannot_disable_current_inventory(self):
        src = example()
        old = nominal(run("layout", src)["wishes"]["M"])
        current = tool_run("layout", dict(src, modules=[old]))
        self.assertTrue(current["archived_nominal_replaced"])
        self.assertEqual(current["handoff"]["unresolved"], ["M"])
        self.assertEqual(current["handoff"]["acknowledged"], 1)
        self.assertNotEqual(current["state"], "pass")

    def test_preserve_stock_when_it_recovers_the_beam(self):
        src = example("standard-mirror")
        original = run("layout", src)
        self.assertNotIn("wishes", original)
        r = run("layout", dict(src, adjustments={"*": {}}))
        self.assertEqual(r["state"], "pass")
        self.assertEqual(r["placement"]["stations"], original["placement"]["stations"])
        self.assertEqual(r["kept_standard"], ["M"])
        self.assertFalse(r["wishes"])

    def test_solve_centre_from_two_rays_and_auto_detect_offset(self):
        src = example("standard-mirror")
        src["nodes"][0]["center_mm"][0] = 97
        r = run("layout", dict(src, adjustments={"*": {}}))
        self.assertEqual(r["wishes"]["M"]["target_mm"], [97, 100, 62.5])
        self.assertEqual(r["mounts"]["M"]["settings"]["x"], -3)
        self.assertNotIn("center_mm", src["nodes"][1])

    def test_pending_and_project_bound_replacement(self):
        src = example()
        source = deepcopy(src)
        result = run("layout", src)
        self.assertEqual(result["state"], "unknown")
        self.assertIn("PENDING", svg(result))
        self.assertEqual(result["mounts"]["M"]["settings"], dict(x=-4.25, y=0, yaw=2.5, pitch=-1.5))
        before = result["placement"]["stations"]["M"]
        self.assertEqual(before["mount"]["state"], "pending")
        candidate = nominal(result["wishes"]["M"])
        r = run("layout", dict(src, modules=[candidate]))
        self.assertEqual(r["state"], "pass")
        self.assertIn("NOMINAL", svg(r))
        self.assertEqual(r["wishes"], {})
        self.assertEqual(result["routes"], r["routes"])
        after = r["placement"]["stations"]["M"]
        for key in ["holes_mm", "center_mm", "anchor_mm", "bounds_mm"]:
            self.assertEqual(before[key], after[key])
        self.assertEqual(after["mount"]["state"], "installed_nominal")
        self.assertEqual(len(after["mount"]["comparisons"]), 3)
        self.assertEqual(src, source)
        self.assertFalse(r["manufacturing_released"])
        self.assertEqual(result["source_sha256"], r["source_sha256"])

    def test_retaining_two_hole_sets_on_partial_return_in_both_orders(self):
        src = core.loads((Path(__file__).parent / "fixtures/archived-adjustable.json").read_text())
        start = run("layout", src)
        self.assertEqual(start["mounts"]["L"]["settings"]["y"], 4.75)
        self.assertEqual(set(start["wishes"]), {"L", "M"})
        for first, second in (("M", "L"), ("L", "M")):
            one = nominal(start["wishes"][first])
            partial = run("layout", dict(src, modules=[one]))
            self.assertEqual(partial["state"], "unknown")
            self.assertEqual(list(partial["wishes"]), [second])
            two = nominal(partial["wishes"][second])
            finish = run("layout", dict(src, modules=[one, two]))
            self.assertEqual(finish["state"], "pass")
            self.assertEqual(finish["wishes"], {})
            for r in (start, partial, finish):
                self.assertEqual(r["placement"]["holes"], 8)

    def test_do_not_accept_stale_foreign_duplicate_or_tampered_module(self):
        src = example()
        r = run("layout", src)
        a = nominal(r["wishes"]["M"])
        b = nominal(dict(r["wishes"]["M"], station="Other"))
        for changed in [
            dict(src, margin_mm=1),
            dict(src, port_heights_mm={"O": 58}),
            dict(src, adjustments={"M": {}}),
        ]:
            with self.assertRaisesRegex(ValueError, "Stale"):
                run("layout", dict(changed, modules=[a]))
        for wrong in [[b], [a, a]]:
            with self.assertRaises(ValueError):
                run("layout", dict(src, modules=wrong))
        a["document"]["meta"]["mount"]["solution"]["normal"] = [1, 0, 0]
        with self.assertRaises(ValueError):
            run("layout", dict(src, modules=[a]))

    def test_reserved_hole_grid_envelope_and_returning_geometry(self):
        for occupied, change in (([[137.5, 125]], 0), ([], 1)):
            src = example()
            src["placement"]["occupied_holes_mm"] = occupied
            src["placement"]["stations"]["M"]["anchor_mm"][0] += change
            r = run("layout", src)
            self.assertEqual(r["state"], "fail")
            self.assertIn("hole", " ".join(r["issues"]))
            candidate = nominal(r["wishes"]["M"])
            self.assertEqual(run("layout", dict(src, modules=[candidate]))["state"], "fail")
        src = core.loads((Path(__file__).parent / "fixtures/archived-adjustable.json").read_text())
        src["nodes"][3]["center_mm"] = [50, 129.75]
        src["nodes"][4]["center_mm"] = [150, 129.75]
        src["nodes"][5]["center_mm"] = [245, 129.75]
        src["placement"]["stations"]["L"]["anchor_mm"] = [150, 125]
        self.assertEqual(run("layout", src)["state"], "fail")

    def test_stock_live_range_and_blocked_orders_cannot_be_made(self):
        for option in (
            {"stock_only": True},
            {"live": True},
            {"reserve": {"x": 3}},
            {"blocks": {"pitch": "L50-UP-C-R1"}},
        ):
            src = example()
            src["adjustments"]["M"] = option
            r = run("layout", src)
            self.assertEqual(r["state"], "unknown")
            self.assertEqual(r["mounts"]["M"]["state"], "unknown")
            self.assertEqual(r["placement"]["holes"], 4)
            with self.assertRaises(core.Unknown):
                nominal(r["wishes"]["M"])
        src = example()
        src["placement"]["stations"]["M"]["motorized"] = 1
        self.assertTrue(run("layout", src)["wishes"]["M"]["live"])

    def test_hole_centres_alone_do_not_prove_bore_compatibility(self):
        for diameter in (4, 8):
            src = example()
            src["placement"]["board"]["hole_diameter_mm"] = diameter
            r = run("layout", src)
            self.assertEqual(r["state"], "unknown")
            self.assertEqual(r["wishes"]["M"]["board_hole_diameter_mm"], diameter)
            self.assertIn("Foot50", r["mounts"]["M"]["issues"][0])
            with self.assertRaises(core.Unknown):
                nominal(r["wishes"]["M"])

    def test_unresolved_payload_never_disappears(self):
        src = core.loads((Path(__file__).parent / "fixtures/archived-adjustable.json").read_text())
        src["nodes"][4]["kind"] = "pbs"
        r = run("layout", src)
        self.assertEqual(set(r["wishes"]), {"M", "L"})
        self.assertIn("missing", r["wishes"]["L"])
        self.assertNotEqual(r["state"], "pass")
        self.assertEqual(r["mounts"]["M"]["state"], "candidate")
        with self.assertRaises(ValueError):
            physical.build(src, r, [], None)

    def test_never_silently_drop_out_of_plane_port_or_forced_axis(self):
        src = example("standard-mirror")
        src.update(adjustments={"*": {}}, port_heights_mm={"O": 60})
        self.assertIn("M", run("layout", src)["wishes"])
        src.pop("port_heights_mm")
        src["adjustments"] = {"M": {"axes": ["y"]}}
        r = run("layout", src)
        self.assertIn("SlideY7", [k["id"] for k in r["mounts"]["M"]["blocks"]])
        with self.assertRaises(ValueError):
            run("layout", dict(src, port_heights_mm={"M": 60}))

    def test_detection_keeps_unassigned_nodes_and_preserves_unknown_datums(self):
        src = core.loads((Path(__file__).parent / "fixtures/archived-adjustable.json").read_text())
        del src["placement"]["stations"]["M"]
        r = run("layout", src)
        self.assertEqual(r["state"], "unknown")
        self.assertEqual(set(r["wishes"]), {"M", "L"})
        m = r["wishes"]["M"]
        self.assertIn("normal", m["missing"])
        self.assertEqual(m["port_heights_mm"], src["port_heights_mm"])
        self.assertEqual([n["id"] for n in m["neighbors"]], ["I", "O"])
        self.assertNotIn("size_mm", m["node"])
        self.assertNotIn("M", src["placement"]["stations"])

    def test_default_constraints_reach_named_axes(self):
        src = example()
        src["adjustments"]["*"] = dict(stock_only=True, reserve={"y": 1})
        r = run("layout", src)
        self.assertTrue(r["wishes"]["M"]["stock_only"])
        self.assertEqual(r["wishes"]["M"]["reserve"]["y"], 1)
        self.assertEqual(r["wishes"]["M"]["reserve"]["x"], 0.5)
        self.assertEqual(r["mounts"]["M"]["state"], "unknown")

    def test_empty_station_stays_pending_until_given_a_datum(self):
        src = example()
        del src["placement"]["stations"]["M"]
        r = run("layout", src)
        self.assertIn("normal", r["wishes"]["M"]["missing"])
        self.assertEqual(r["state"], "unknown")
        src["adjustments"]["M"].update(normal_az_deg=-45, radius_mm=2)
        for e in src["edges"]:
            del e["radius_mm"]
        r = run("layout", src)
        self.assertEqual(r["wishes"]["M"]["reference"], "custom")
        self.assertEqual([e["radius_mm"] for e in r["routes"]], [2, 2])
        self.assertEqual(r["placement"]["holes"], 4)

    def test_unanchored_position_and_new_mirror(self):
        src = example()
        s = src["placement"]["stations"]["M"]
        s.pop("anchor_mm")
        s["record"] = "custom"
        src["adjustments"]["M"]["normal_az_deg"] = -45
        r = run("layout", src)
        self.assertEqual(r["wishes"]["M"]["anchor_mm"], [112.5, 100])
        self.assertEqual(r["mounts"]["M"]["settings"]["x"], -4.25)
