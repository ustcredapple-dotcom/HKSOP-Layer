"""Selection uses named matrices, one shared tuple, mounting datums and actuator identity."""

import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree

from hksop.delivery import issue as write_bundle
from hksop.delivery import verify
from hksop.language import matrix
from hksop.library import module
from hksop.tools import decode, run


def package(doc, height):
    data = deepcopy(doc)
    data.pop("constraints")
    data["id"] = "Short" if height != 75 else "Tall"
    native = matrix.document(data)
    native["meta"] = dict(
        module=dict(format=module.FORMAT, id=data["id"], evidence="teaching", revision="1"),
        step=dict(file=module.STEP_NAME, sha256="a" * 64, bytes=27),
        manufacturing_released=False,
        layout=dict(
            size_mm=[150, 50],
            height_mm=height,
            motorized=0,
            holes_mm=[[x, y] for x in (-25, 25) for y in (-12.5, 12.5)],
            ports={
                "I": dict(offset_mm=[-50, 0], direction=[0, 1]),
                "O": dict(offset_mm=[50, 0], direction=[0, 1]),
            },
        ),
    )
    return dict(document=native, models=[])


def example():
    case = decode((Path(__file__).parents[1] / "docs/examples/pair-design.json").read_text())
    doc = case["document"]
    case["modules"] = [package(doc, 75), package(doc, 62.5)]
    return case


class Atomic(unittest.TestCase):
    def test_setup_does_not_require_a_motor_but_explicit_actuation_wins(self):
        case = example()
        case["placement"].pop("motorized")
        active, passive = case["modules"]
        active["document"]["meta"]["layout"].update(height_mm=62.5, motorized=1)
        original = deepcopy(case)
        for order in (case["modules"], list(reversed(case["modules"]))):
            r = run("module_layout", dict(case, modules=order))
            self.assertEqual(r["module"]["id"], "Short")
            self.assertEqual(r["trials"][-1]["motorized"], 0)
        self.assertEqual(case, original)
        case["placement"]["motorized"] = 1
        self.assertEqual(run("module_layout", case)["module"]["id"], "Tall")
        case["placement"].pop("motorized")
        passive["document"]["meta"]["layout"]["height_mm"] = 75
        r = run("module_layout", case)
        self.assertEqual(r["module"]["id"], "Tall")
        self.assertEqual([attempt["state"] for attempt in r["trials"]], ["fail", "pass"])

    def test_board_and_transfer_witness(self):
        case = example()
        original = deepcopy(case)
        r = run("module_layout", case)
        self.assertEqual(case, original)
        self.assertEqual(r["state"], "pass")
        self.assertEqual(r["trials"][0]["reason"], "Optical height mismatch")
        self.assertEqual(r["module"]["id"], "Short")
        self.assertEqual(r["layout"]["module"]["center_mm"], [150, 100])
        self.assertEqual(r["witness"], dict(yaw1=-50, pitch1=20, yaw2=50, pitch2=-20))
        self.assertTrue(all(x == 0 for x in r["outputs"]["O"].values()))
        self.assertFalse(r["manufacturing_released"])
        with tempfile.TemporaryDirectory() as t:
            folder = Path(t) / "preview"
            write_bundle(folder, "module_layout", case, r)
            self.assertTrue(verify(folder, run)["recomputed"])
            ElementTree.parse(folder / "board.svg")

    def test_matrix_is_not_a_single_sample(self):
        case = example()
        # The changed column is multiplied by a zero input at this point.
        # It is still a different transfer law and cannot be selected.
        case["document"]["A"][0][2] = 42
        r = run("module_layout", case)
        self.assertEqual(r["state"], "fail")
        self.assertIn("transfer mismatch", r["trials"][-1]["reason"])

    def test_anchor_spacing_grid_and_envelopes(self):
        for issue in ("shifted", "off_grid", "direction", "collision", "motor", "board"):
            case = example()
            p = case["placement"]
            if issue == "shifted":
                p["ports"]["I"]["point_mm"][0] += 1
            elif issue == "off_grid":
                for port in p["ports"].values():
                    port["point_mm"][1] += 1
            elif issue == "direction":
                p["ports"]["O"]["direction"] = [0, -1]
            elif issue == "collision":
                p["obstacles"] = [dict(id="Obstacle", size_mm=[10, 10], center_mm=[160, 100])]
            elif issue == "motor":
                p["motorized"] = 1
            elif issue == "board":
                p["board_mm"] = [210, 200]
            self.assertEqual(run("module_layout", case)["state"], "fail", issue)

    def test_plain_unknown_boundary_without_matrix(self):
        case = example()
        m = case["document"]
        case["document"] = dict(
            format="HKSOP/0.7",
            id="Target",
            mode="intent",
            root="F",
            maps={"F": {"op": "unknown", "in": ["I"], "out": ["O"]}},
            vectors={"I": {"v": m["inputs"]["I"]}, "O": {}},
            units=m["units"],
            constraints=m["constraints"],
        )
        r = run("module_layout", case)
        self.assertFalse(r["matrix_checked"])
        self.assertEqual(r["state"], "pass")

    def test_expanding_a_travel_range_is_rejected(self):
        case = example()
        case["document"]["factors"]["yaw1"]["range"] = [-500, 500]
        self.assertEqual(run("module_layout", case)["state"], "fail")

    def test_unknown_hole_pattern_stays_unknown(self):
        case = example()
        del case["modules"][1]["document"]["meta"]["layout"]["holes_mm"]
        self.assertEqual(run("module_layout", case)["state"], "unknown")
