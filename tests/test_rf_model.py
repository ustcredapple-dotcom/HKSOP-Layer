"""Synthetic single-cell AOM calibration, including return passes."""

import unittest
from copy import deepcopy
from fractions import Fraction as Q

from hksop.engine.analysis import diagnose
from hksop.engine.pipeline import compile_case
from hksop.engine.point import evaluate
from hksop.engine.polynomial import expand
from hksop.language import core


def document(*, stokes=False, double=False):
    beam = {"lambda": 780, "power": 100, "freqShift": 2, "dx": 3, "da": -4, "dh": 5, "db": 6}
    if stokes:
        beam.update(s1=36, s2=-48, s3=80)
    params = dict(
        fields=list(beam),
        device="A1",
        rf="@F",
        drive="@P",
        order=1,
        calibration=dict(
            source="synthetic",
            wavelength_nm=780,
            rf_mhz=[75, 85],
            drive_w=[0, 1],
            eta=[[0, Q(9, 10)], [0, Q(7, 10)]],
            reference_mhz=80,
            slope_urad_per_mhz=[150, 200],
        ),
    )
    first = {"op": "bench_aom_rf", "in": ["I"], "out": ["O"], "params": params}
    doc = dict(
        format=core.FORMAT,
        id="Cell",
        mode="candidate",
        root="Forward",
        maps={"Forward": first},
        vectors={"I": {"v": beam}, "O": {}},
        factors={
            "F": dict(role="control", unit="MHz", range=[75, 85], value=80),
            "P": dict(role="control", unit="W", range=[0, 1], value=Q(1, 2)),
        },
    )
    if double:
        doc["root"] = "Path"
        doc["vectors"]["V"] = {}
        doc["maps"]["Return"] = {**deepcopy(first), "in": ["V"]}
        first["out"] = ["V"]
        doc["maps"]["Path"] = {
            "op": "group",
            "in": ["I"],
            "out": ["O"],
            "children": ["Forward", "Return"],
        }
    return doc


def compile_rf(doc):
    return compile_case(doc, ["bench@1"])


def output(doc):
    return evaluate(compile_rf(doc))["outputs"]["O"]


class RFModel(unittest.TestCase):
    def test_four_corners_and_bilinear_interior(self):
        doc = document(stokes=True)
        graph = compile_rf(doc)
        for f, p, eta in (
            (75, 0, 0),
            (75, 1, Q(9, 10)),
            (85, 0, 0),
            (85, 1, Q(7, 10)),
            (80, Q(1, 2), Q(2, 5)),
            (Q(165, 2), Q(1, 2), Q(3, 8)),
        ):
            with self.subTest(f=f, p=p):
                graph["factors"]["F"]["value"] = f
                graph["factors"]["P"]["value"] = p
                beam = evaluate(graph)["outputs"]["O"]
                for field, value in doc["vectors"]["I"]["v"].items():
                    if field in ("power", "s1", "s2", "s3"):
                        value *= eta
                    if field in ("da", "db"):
                        value += (f - 80) * (150 if field == "da" else 200)
                    if field == "freqShift":
                        value += f
                    self.assertEqual(beam[field], value)
                    self.assertNotIsInstance(beam[field], float)

    def test_offset_cell_and_fixed_settings(self):
        doc = document()
        doc["factors"] = {
            "F": dict(role="fixed", unit="MHz", value=Q(155, 2)),
            "P": dict(role="fixed", unit="W", value=Q(5, 2)),
        }
        params = doc["maps"]["Forward"]["params"]
        params["order"] = -1
        params["calibration"].update(drive_w=[1, 3], eta=[[0.2, 0.6], [0.4, 0.8]])
        original = deepcopy(doc)
        beam = output(doc)
        self.assertEqual(doc, original)
        self.assertEqual(beam["power"], 55)
        self.assertEqual(beam["freqShift"], Q(-151, 2))
        self.assertEqual((beam["da"], beam["db"]), (371, 506))
        self.assertEqual(output(core.loads(core.dumps(doc))), beam)

    def test_local_derivatives_keep_units_and_coupling(self):
        report = diagnose(compile_rf(document()), ["O.power", "O.freqShift", "O.da", "O.db"])
        self.assertEqual(report["controls"], ["F", "P"])
        self.assertEqual(report["rank"], 2)
        self.assertAlmostEqual(report["J"][0][0], -1)
        self.assertAlmostEqual(report["J"][0][1], 80)
        self.assertEqual(report["J"][1:], [[1, 0], [150, 0], [200, 0]])
        self.assertEqual(report["units"]["F"], "MHz")
        self.assertEqual(report["units"]["P"], "W")

    def test_return_can_change_calibration_order_and_coordinates(self):
        doc = document(double=True)
        self.assertEqual(output(doc)["power"], 16)
        self.assertEqual(output(doc)["freqShift"], 162)
        doc["factors"]["F"]["value"] = 85
        back = doc["maps"]["Return"]["params"]
        back["order"] = -1
        back["calibration"].update(
            eta=[[0, 1], [0, 1]], slope_urad_per_mhz=[150, -200], source="synthetic return"
        )
        beam = output(doc)
        self.assertEqual(beam["power"], Q(35, 2))
        self.assertEqual(beam["freqShift"], 2)
        self.assertEqual((beam["da"], beam["db"]), (-4, 2006))

    def test_double_pass_is_one_exact_polynomial_on_the_closed_cell(self):
        graph = compile_rf(document(double=True))
        terms = expand(graph, ["F", "P"], ["O.power", "O.freqShift"])
        self.assertEqual(terms["O.freqShift"], {(0, 0): 2, (1, 0): 2})
        self.assertEqual(terms["O.power"], {(0, 2): 576, (1, 2): Q(-48, 5), (2, 2): Q(1, 25)})

    def test_repeated_device_must_share_both_factor_ids(self):
        for key, name in (("rf", "F"), ("drive", "P")):
            doc = document(double=True)
            doc["factors"]["Other"] = deepcopy(doc["factors"][name])
            back = doc["maps"]["Return"]["params"]
            back[key] = "@Other"
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "share"):
                compile_rf(doc)
            back["device"] = "A2"
            self.assertEqual(output(doc)["power"], 16)

    def test_hardware_and_device_are_one_to_one(self):
        doc = document(double=True)
        forward, back = doc["maps"]["Forward"], doc["maps"]["Return"]
        forward["hardware"] = "synthetic/A1"
        for value in (None, "", "synthetic/A1"):
            back["hardware"] = value
            self.assertEqual(output(doc)["power"], 16)
        back["hardware"] = "synthetic/A2"
        with self.assertRaisesRegex(ValueError, "one-to-one"):
            compile_rf(doc)
        back["hardware"] = "synthetic/A1"
        back["params"]["device"] = "A2"
        with self.assertRaisesRegex(ValueError, "one-to-one"):
            compile_rf(doc)
        for key, name in (("rf", "F"), ("drive", "P")):
            doc["factors"][name + "2"] = deepcopy(doc["factors"][name])
            back["params"][key] = "@" + name + "2"
        with self.assertRaisesRegex(ValueError, "one-to-one"):
            compile_rf(doc)
        back["hardware"] = "synthetic/A2"
        self.assertEqual(output(doc)["power"], 16)

    def test_catalog_generated_hardware_id(self):
        doc = document(double=True)
        for name in ("Forward", "Return"):
            params = doc["maps"][name]["params"]
            del params["rf"], params["drive"]
        kind = dict(
            params=dict(rf="@frequency", drive="@power"),
            factors=dict(frequency=doc["factors"].pop("F"), power=doc["factors"].pop("P")),
        )
        catalog = dict(
            format="HKSOP-Components/1",
            id="synthetic@1",
            types={"rf": kind},
            instances={
                "A1": dict(
                    type="rf", maps=["Forward", "Return"], bind=dict(frequency="F", power="P")
                )
            },
        )
        graph = compile_case(doc, ["bench@1"], catalogs=[catalog])
        self.assertEqual(graph["maps"]["Forward"]["hardware"], "synthetic@1/A1")
        self.assertEqual(evaluate(graph)["outputs"]["O"]["power"], 16)

    def test_wavelength_must_be_proven_at_each_pass(self):
        doc = document(double=True)
        doc["vectors"]["I"]["v"]["lambda"] = "@Wave"
        doc["factors"]["Wave"] = dict(role="fixed", unit="nm", value=780)
        self.assertEqual(output(doc)["lambda"], 780)
        doc["maps"]["Return"]["params"]["calibration"]["wavelength_nm"] = 781
        with self.assertRaises(core.Unknown):
            compile_rf(doc)
        for value in (None, 779, "@Wave"):
            doc = document()
            doc["vectors"]["I"]["v"]["lambda"] = value
            doc["factors"]["Wave"] = dict(role="control", unit="nm", range=[779, 781], value=780)
            with self.subTest(value=value), self.assertRaises(core.Unknown):
                compile_rf(doc)

    def test_uncovered_domain_never_extrapolates(self):
        for name, bounds in (("F", None), ("F", [74, 85]), ("P", [0, 2])):
            doc = document()
            doc["factors"][name]["range"] = bounds
            with self.subTest(name=name, bounds=bounds), self.assertRaises(core.Unknown):
                compile_rf(doc)
        doc["factors"]["P"] = dict(role="control", unit="W", choices=[0, 2], value=0)
        with self.assertRaises(core.Unknown):
            compile_rf(doc)
        graph = compile_rf(document())
        graph["factors"]["F"] = dict(role="fixed", unit="MHz", value=86)
        with self.assertRaises(core.Unknown):
            evaluate(graph)
        doc = document()
        doc["factors"]["P"]["value"] = None
        with self.assertRaises(core.Unknown):
            evaluate(compile_rf(doc))

    def test_incomplete_calibration_is_unknown(self):
        doc = document()
        del doc["maps"]["Forward"]["params"]["calibration"]
        with self.assertRaises(core.Unknown):
            compile_rf(doc)
        for field in document()["maps"]["Forward"]["params"]["calibration"]:
            doc = document()
            del doc["maps"]["Forward"]["params"]["calibration"][field]
            with self.subTest(field=field), self.assertRaises(core.Unknown):
                compile_rf(doc)
        doc = document()
        doc["maps"]["Forward"]["params"]["calibration"]["eta"][1][0] = None
        with self.assertRaises(core.Unknown):
            compile_rf(doc)

    def test_invalid_cell(self):
        for key, value in (
            ("source", ""),
            ("wavelength_nm", -1),
            ("rf_mhz", [85, 75]),
            ("rf_mhz", [75, 80, 85]),
            ("drive_w", [0, 0]),
            ("drive_w", [-1, 1]),
            ("eta", [[0, 1]]),
            ("eta", [[0, 1], [1]]),
            ("eta", [[0, 1], [1, 2]]),
            ("eta", [[0, 1], [-1, 0]]),
            ("eta", [[0, 1], [0, True]]),
            ("reference_mhz", 86),
            ("slope_urad_per_mhz", [0]),
            ("slope_urad_per_mhz", [float("nan"), 0]),
        ):
            doc = document()
            doc["maps"]["Forward"]["params"]["calibration"][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                compile_rf(doc)

    def test_invalid_settings_and_fields(self):
        for change in (
            {"rf": 80},
            {"drive": 1},
            {"device": ""},
            {"eta": 1},
            {"order": 0},
            {"order": 2},
            {"order": True},
            {"fields": ["freqShift", "power"]},
        ):
            doc = document()
            doc["maps"]["Forward"]["params"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                compile_rf(doc)
        invalid = (("P", "unit", "mW"), ("F", "unit", "Hz"), ("F", "role", "noise"))
        for name, field, value in invalid:
            doc = document()
            doc["factors"][name][field] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                compile_rf(doc)

    def test_legacy_selected_order_unchanged(self):
        doc = document()
        m = doc["maps"]["Forward"]
        m["op"] = "bench_aom"
        m["params"] = dict(fields=m["params"]["fields"], rf=80, order=-1, eta=Q(3, 4))
        beam = output(doc)
        self.assertEqual((beam["power"], beam["freqShift"], beam["da"]), (75, -78, -4))
