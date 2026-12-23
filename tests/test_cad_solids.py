"""Integration tests using actual STEP transfers through the optional kernel."""

import json
import math
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from hksop.library import review

if find_spec("OCP") is not None:
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer

    from hksop.cad import solids as cad


def shift(x=0, y=0, z=0):
    return [[1, 0, 0, x], [0, 1, 0, y], [0, 0, 1, z], [0, 0, 0, 1]]


def block(x, y, z, side=2):
    return BRepPrimAPI_MakeBox(gp_Pnt(x, y, z), side, side, side).Shape()


def beam(x, y, radius=0.5, exclude=()):
    return dict(start_mm=[x, y, -10], end_mm=[x, y, 10], radius_mm=radius, exclude=list(exclude))


@unittest.skipUnless(find_spec("OCP"), "cadquery-ocp is optional")
class Geometry(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "assembly.step"
        self.spec = dict(
            size_mm=[50, 37.5, 5], origin_mm=[12.5, 12.5], pitch_mm=12.5, hole_diameter_mm=6
        )

    def audit(self, shapes, beams=()):
        cad.export(shapes, self.path)
        out = cad.verify(shapes, self.path, list(beams))
        json.dumps(out, allow_nan=False)
        self.assertFalse(out["manufacturing_released"])
        return out

    def test_rotated_step_preserves_world_pose_and_triangle_winding(self):
        cad.export({"X": cad.transform(block(0, 0, 0), shift(2))}, self.path)
        turn = [[0, -1, 0, 3], [1, 0, 0, 7], [0, 0, 1, -1], [0, 0, 0, 1]]
        body = cad.load_step(self.path, turn)
        tris = cad.triangles(body)
        self.assertEqual(len(tris), 12)
        center = (2, 10, 0)
        for a, b, c in tris:
            ab = [y - x for x, y in zip(a, b)]
            ac = [y - x for x, y in zip(a, c)]
            normal = [ab[i - 2] * ac[i - 1] - ab[i - 1] * ac[i - 2] for i in range(3)]
            self.assertGreater(sum(n * (x - m) for n, x, m in zip(normal, a, center)), 0)
        out = self.audit({"M.右": body})
        self.assertEqual(out["state"], "pass", out)
        self.assertEqual(out["readback"]["M.右"]["bounds_mm"], [1, 9, -1, 3, 11, 1])

    def test_held_board_uses_both_orders_for_possible_intersections(self):
        shapes = {"M/A": block(0, 0, 0), "M/B": block(1, 0, 0)}
        cad.export(shapes, self.path)
        for pair in [(0, 4), (4, 0)]:
            with patch.object(cad, "_overlap", side_effect=pair):
                out = cad.verify(
                    shapes, self.path, [], intersection_issue=review.intersection_issue
                )
            self.assertEqual(out["counts"]["boolean_tests"], 2)
            self.assertEqual(out["state"], "unknown")
            self.assertFalse(out["issues"] or out["collisions"])
            (contact,) = out["uncertain_contacts"]
            self.assertEqual(contact["reason"], "order_dependent")
            self.assertEqual((contact["forward_mm3"], contact["reverse_mm3"]), pair)
        stable = cad.verify(shapes, self.path, [], intersection_issue=review.intersection_issue)
        self.assertEqual(stable["state"], "fail")
        self.assertAlmostEqual(stable["collisions"][0]["volume_mm3"], 4)
        self.assertFalse(stable["uncertain_contacts"])

    def test_board_volume_and_holes(self):
        p = cad.board(self.spec)
        holes = cad.mounting_holes(cad.transform(p, shift(z=5)))
        self.assertEqual(holes, [(x, y, 3) for x in (12.5, 25, 37.5) for y in (12.5, 25)])
        out = self.audit({"BOARD": p, "pin": block(11.5, 11.5, -3)}, [beam(25, 25)])
        self.assertEqual(out["state"], "pass", out)
        self.assertAlmostEqual(
            out["readback"]["BOARD"]["volume_mm3"], (50 * 37.5 - 6 * math.pi * 9) * 5
        )
        self.assertGreater(out["counts"]["boolean_tests"], 0)
        self.assertGreater(out["counts"]["beam_distance_tests"], 0)

    def test_chamfered_hole_keeps_bore_radius_and_ignores_external_boss(self):
        axis = gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1))
        boss = BRepPrimAPI_MakeCylinder(axis, 8, 4).Shape()
        hole = BRepPrimAPI_MakeCylinder(axis, 3, 5).Shape()
        chamfer = BRepPrimAPI_MakeCone(axis, 3.4, 3, 0.4).Shape()
        ring = BRepAlgoAPI_Cut(BRepAlgoAPI_Cut(boss, hole).Shape(), chamfer).Shape()
        self.assertEqual(cad.mounting_holes(ring), [(0, 0, 3)])

    def test_board_contacts_and_penetration(self):
        p = cad.board(self.spec)
        top = block(2, 2, 0)
        out = self.audit({"BOARD": p, "A": top})
        self.assertEqual(out["state"], "pass", out)
        out = self.audit({"BOARD": p, "A": cad.transform(top, shift(z=-1))})
        self.assertEqual(out["state"], "fail")
        self.assertAlmostEqual(out["collisions"][0]["volume_mm3"], 4)
        self.assertEqual(out["internal_collisions"], [])

    def test_repeated_instance_and_containment(self):
        a = block(0, 0, 0, 5)
        out = self.audit({"M1": a, "M2": a, "I": block(1, 1, 1, 1)})
        self.assertEqual(out["state"], "fail")
        self.assertEqual(set(out["readback"]), {"M1", "M2", "I"})
        volumes = [round(x["volume_mm3"]) for x in out["collisions"]]
        self.assertEqual(sorted(volumes), [1, 1, 125])

    def test_assembly_internal_intersection_is_not_a_layout_collision(self):
        group = cad.compound([block(0, 0, 0), block(1, 1, 1)])
        self.assertEqual(len(cad.members(group)), 2)
        out = self.audit({"vendor": group})
        self.assertEqual(out["state"], "fail", out)
        self.assertEqual(out["collisions"], [])
        self.assertAlmostEqual(out["internal_collisions"][0]["volume_mm3"], 1)

    def test_beam_exemption_is_local_to_one_segment(self):
        shapes = {"optic": block(0, 0, 0), "case": block(0, 0, 3), "other": block(10, 10, 0)}
        out = self.audit(shapes, [beam(1, 1, exclude=["optic"]), beam(1, 1)])
        self.assertEqual(out["state"], "fail")
        hits = {(i["beam_index"], i["instance"]) for i in out["obstructions"]}
        self.assertEqual(hits, {(0, "case"), (1, "case"), (1, "optic")})
        self.assertEqual(out["counts"]["beam_excluded"], 1)
        self.assertEqual(out["counts"]["beam_box_separated"], 2)

    def test_beam_checks_radius_and_board(self):
        p = cad.board(self.spec)
        out = self.audit({"BOARD": p}, [beam(12.5, 12.5, 3.1)])
        self.assertEqual(out["state"], "fail")
        self.assertEqual(out["obstructions"][0]["instance"], "BOARD")
        out = self.audit({"part": block(1, 1, 1)}, [beam(0.5, 2)])
        self.assertEqual(out["state"], "fail", out)

    def test_missing_geometry_and_unknown_exclusion_never_pass(self):
        shapes = {"A": block(1, 1, 1)}
        self.assertEqual(cad.verify(shapes, self.path, [])["state"], "unknown")
        out = self.audit(shapes, [beam(0, 0, exclude=["unknown"])])
        self.assertEqual(out["state"], "unknown")
        self.assertEqual(cad.verify({"B": shapes["A"]}, self.path, [])["state"], "fail")
        self.assertEqual(cad.verify({"A": block(2, 1, 1)}, self.path, [])["state"], "fail")

    def test_open_faces_do_not_count_as_collision_free_geometry(self):
        box = block(0, 0, 0)
        face = TopExp_Explorer(box, TopAbs_FACE).Current()
        for shape in (face, cad.compound([box, face])):
            out = self.audit({"partial": shape})
            self.assertEqual(out["state"], "unknown", out)
            self.assertFalse(out["readback"]["partial"]["usable"])
            projection, closed = cad.load_projection(self.path, shift())
            self.assertFalse(closed)
            self.assertTrue(cad.triangles(projection))
            with self.assertRaises(RuntimeError):
                cad.load_step(self.path, shift())

    def test_same_volume_and_envelope_but_shifted_bore(self):
        def bored(x):
            axis = gp_Ax2(gp_Pnt(x, 5, 0), gp_Dir(0, 0, 1))
            bore = BRepPrimAPI_MakeCylinder(axis, 1, 11).Shape()
            return BRepAlgoAPI_Cut(block(0, 0, 0, 10), bore).Shape()

        cad.export({"item": bored(3)}, self.path)
        out = cad.verify({"item": bored(7)}, self.path, [])
        self.assertEqual(out["state"], "fail", out)
        self.assertGreater(out["readback"]["item"]["delta_center_mm"], 0.01)

    def test_invalid_inputs(self):
        for i, j, v in ((3, 0, 1), (0, 0, -1), (0, 0, 2), (1, 0, 1), (0, 3, float("inf"))):
            m = shift()
            m[i][j] = v
            with self.assertRaises(ValueError):
                cad.transform(block(0, 0, 0), m)
        for changes in ({"hole_diameter_mm": 13}, {"origin_mm": [1, 1]}, {"pitch_mm": 11}):
            with self.assertRaises(ValueError):
                cad.board(self.spec | changes)
        self.path.write_text("invalid STEP")
        with self.assertRaises(ValueError):
            cad.load_step(self.path, shift())
