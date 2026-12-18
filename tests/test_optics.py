"""Physical units, shared hardware, catalog limits and optical map invariants."""

import json
import unittest
from fractions import Fraction as Q

from hksop.engine.pipeline import compile_case
from hksop.engine.point import evaluate
from hksop.language import core
from hksop.library.catalog import catalog, check_part, native_lens, native_mount, select
from hksop.library.models import MODELS, validate_params, validate_state


class CatalogTests(unittest.TestCase):
    def test_offline_sources_and_isolation(self):
        rows = catalog()
        self.assertEqual(len(rows), 91)
        self.assertEqual(sum(row["kind"] != "mount" for row in rows.values()), 85)
        for sku, row in rows.items():
            self.assertEqual(row["sku"], sku)
            self.assertIn("lbtek.com/product/", row["source"])
            if row["kind"] != "mount":
                self.assertEqual(row["brand"], "LBTEK")
                lo, hi = row["band_nm"]
                for wave in (lo, hi):
                    self.assertIn(sku, select(row["kind"], wave))
            if row["brand"] == "Kungshu":
                self.assertEqual(rows[row["proxy_sku"]]["brand"], "LBTEK")
                self.assertFalse(row["proxy_verified"])
                self.assertIsNone(row["motor_steps_per_turn"])
        rows["BDM1-UVA"]["band_nm"][0] = 999
        self.assertEqual(catalog()["BDM1-UVA"]["band_nm"][0], 300)

    def test_selection_limits_and_unknowns(self):
        self.assertEqual(select("mirror", 399, diameter_mm=25.4), ["BDM1-UVA"])
        self.assertEqual(select("pbs", 399), ["PBS24-399"])
        self.assertFalse(select("pbs", 399.01))
        self.assertEqual(select("aom", 399, rf_mhz=100, min_clear_mm=1), ["AOM10-399-100"])
        self.assertFalse(select("aom", 399, min_efficiency=0))
        self.assertTrue(select("aom", 552))
        self.assertFalse(select("aom", 556))
        self.assertEqual(select("dump", 399), ["LBT1"])
        self.assertEqual(select("dump", 556, min_max_power_w=11), ["LBT1"])
        self.assertEqual(select("dump", 556, max_power_w=10), ["LBC1"])
        self.assertFalse(select("mirror", 399, max_diameter_mm=True))
        for value in (None, True, -10, 0, float("inf"), float("nan"), "399"):
            self.assertFalse(select("mirror", value))
        self.assertEqual(
            select("mount", None, diameter_mm=25.4), ["LOUC1-DR", "LOUC1-LL", "MT-AM1S5"]
        )

    def test_assignment_audit(self):
        for sku, kind, nm, filters, expected in [
            ("AOM10-399-100", "aom", 399, {"rf_mhz": 100}, "pass"),
            ("AOM10-399-100", "aom", 399, {"rf_mhz": 200}, "fail"),
            ("AOM10-399-100", "aom", 399, {"min_efficiency": 0.7}, "unknown"),
            ("AOM10-399-100", "aom", 556, {"min_efficiency": 0.7}, "fail"),
            ("PBS24-399", "mirror", 399, {}, "fail"),
            ("PBS24-399", "pbs", None, {}, "unknown"),
            ("LOUC1-DR", "mount", None, {}, "unknown"),
            ("MT-AM1S5", "mount", None, {}, "pass"),
            ("unlisted", "mount", None, {}, "unknown"),
        ]:
            with self.subTest(sku=sku, kind=kind, nm=nm, filters=filters):
                result = check_part(sku, kind, nm, **filters)
                self.assertEqual(result["state"], expected)
                self.assertEqual(bool(result["issues"]), expected != "pass")
                self.assertFalse(result["manufacturing_released"])
                json.dumps(result, allow_nan=False)

    def test_genuine_focal_length_and_shared_maps(self):
        maps = ["Forward", "Return"]
        item = native_lens("CX20613-A", 399, maps)
        self.assertEqual(item["types"]["CX20613-A"]["params"]["focal"], Q("100.3"))
        maps.clear()
        self.assertEqual(item["instances"]["objective"]["maps"], ["Forward", "Return"])
        with self.assertRaises(ValueError):
            native_lens("CX10613-A", 399, ["L"])
        for bad in ([], ["L", "L"], ["-"], "L"):
            with self.assertRaises(ValueError):
                native_lens("CX10613", 399, bad)

    def test_mount_is_mechanical_angle(self):
        item = native_mount("LOUC1-DR", ["M1", "M2"], turns=0.001, axis="tipA", limit_urad=100)
        self.assertEqual(item["instances"]["holder"]["bind"], {"tilt": "tipA"})
        factor = item["types"]["LOUC1-DR"]["factors"]["tilt"]
        self.assertEqual(factor["range"], [-100, 100])
        self.assertAlmostEqual(float(factor["value"]), 6.981317, places=6)
        self.assertIn("MT-AM1S5", factor["source"])
        for kwargs in (
            {"turns": 11},
            {"turns": 1, "limit_urad": 100},
            {"limit_urad": 70_000},
            {"turns": True},
        ):
            with self.assertRaises(ValueError):
                native_mount("LOUC1-DR", ["M"], **kwargs)


def mapping(op, params, outputs=("O",)):
    return {"op": op, "in": ["I"], "out": list(outputs), "params": params}


class MapValidationTests(unittest.TestCase):
    def test_registry(self):
        self.assertEqual(set(MODELS), {"ray1@2", "gaussian@1", "polarization@2", "bench@1"})
        self.assertEqual(MODELS["polarization@2"].PERIODS["phi"], {"unit": "deg", "period": 180})
        for name, model in MODELS.items():
            self.assertEqual(model.ID, name)
            self.assertTrue(all(fn.preserve_fields for fn in model.OPS.values()))

    def test_native_ports_and_response_signs(self):
        ops = MODELS["ray1@2"].OPS
        split = ops["split"](mapping("split", {"signs": [1, -1]}, ["T", "R"]))
        self.assertEqual(split["T.dx"], ["*", 1, "I.dx"])
        self.assertEqual(split["R.da"], ["*", -1, "I.da"])
        self.assertNotIn("T.power", split)
        params = {"turn": [{"factor": "@tip", "gain": Q(1, 2)}], "sign": -1}
        mirror = ops["mirror"](mapping("mirror", params))
        self.assertEqual(mirror["O.da"], ["+", ["*", -1, "I.da"], ["*", 1, "@tip"]])
        for bad in (
            mapping("split", {"signs": [1]}, ["T", "R"]),
            mapping("mirror", {"turn": ["@tip", "@tip"]}),
            mapping("mirror", {"turn": [1]}),
            mapping("space", {"length": 1}, ["I"]),
            mapping("space", {"length": -1}),
            mapping("lens", {"focal": 0}),
        ):
            with self.assertRaises(ValueError):
                ops[bad["op"]](bad)

    def test_missing_units_and_unresolved_controls(self):
        op = mapping("bench_mirror", {"fields": ["dx", "da"], "turn": ["@tip"]})
        with self.assertRaises(ValueError):
            validate_params(op, {"tip": {"unit": "deg", "value": 1}})
        with self.assertRaises(core.Unknown):
            validate_params(op, {"tip": {"unit": "urad", "value": None}})
        for bad in (
            mapping("bench_hwp", {"axis": 90, "fields": ["power"]}),
            mapping("bench_aom", {"order": 1, "rf": 80, "fields": ["power", "freqShift"]}),
            mapping("bench_coupler", {"eta": 2, "fields": ["power"]}),
            mapping("bench_sampler", {"reflectance": 0, "fields": ["power"]}),
        ):
            with self.assertRaises(ValueError):
                validate_params(bad)

    def test_unphysical_states(self):
        for bad in (
            {"power": -1},
            {"dx": 0},
            {"lambda": 0},
            {"power": True},
            {"qRe": 0, "qIm": 0},
            {"power": 1, "s1": 1, "s2": 1, "s3": 0},
        ):
            with self.assertRaises(ValueError):
                validate_state(bad)


def document(op, state, params, outputs=("O",)):
    return dict(
        format=core.FORMAT,
        mode="candidate",
        id="sample",
        root="M",
        vectors={"I": {"v": state}, **{k: {} for k in outputs}},
        maps={"M": mapping(op, params, outputs)},
    )


def bench(op, state, **params):
    ports = ("T", "R") if op in ("pbs", "sampler") else ("O",)
    doc = document("bench_" + op, state, dict(params, fields=list(state)), ports)
    return evaluate(compile_case(doc, ["bench@1"]))["outputs"]


class OpticalPipelineTests(unittest.TestCase):
    def test_native_and_bench_propagation(self):
        ray = dict(dx=10, da=200, qRe=1, qIm=100)
        doc = document("space+q_space", ray, {"length": 150})
        out = evaluate(compile_case(doc, ["ray1@2", "gaussian@1"]))["outputs"]
        self.assertEqual(out, {"O": dict(dx=40, da=200, qRe=151, qIm=100)})
        self.assertEqual(out, bench("space", ray, length=150))

    def test_full_angle_and_periodic_comparison(self):
        doc = document("hwp", {"phi": 20}, {"axis": 120})
        doc["constraints"] = [{"lhs": "O.phi", "cmp": "==", "rhs": 40, "use": "target"}]
        result = evaluate(compile_case(doc, ["polarization@2"]))
        self.assertEqual(result["outputs"]["O"]["phi"], 220)
        self.assertTrue(result["comparisons"][0]["satisfied"])

    def test_lens_binding_and_gaussian_q(self):
        lens = native_lens("CX10613", 399, ["M"])
        doc = document("lens", dict(dx=50, da=0), {})
        result = evaluate(compile_case(doc, ["ray1@2"], catalogs=[lens]))
        self.assertEqual(result["outputs"]["O"], dict(dx=50, da=-500))
        out = bench("lens", dict(dx=50, da=0, qRe=0, qIm=100), focal=100)
        self.assertEqual(out["O"], dict(dx=50, da=-500, qRe=-50, qIm=50))
        self.assertEqual(doc["maps"]["M"]["params"], {})

    def test_shared_mirror_axis_on_return(self):
        doc = document("mirror", dict(dx=0, da=0), {}, outputs=("V",))
        doc["root"] = "Path"
        doc["vectors"]["O"] = {}
        doc["maps"].update(
            {
                "Return": {"op": "mirror", "in": ["V"], "out": ["O"]},
                "Path": {"op": "group", "in": ["I"], "out": ["O"], "children": ["M", "Return"]},
            }
        )
        holder = native_mount("LOUC1-DR", ["M", "Return"], turns=0.001, axis="tipA")
        compiled = compile_case(doc, ["ray1@2"], catalogs=[holder])
        self.assertEqual(set(compiled["factors"]), {"tipA"})
        self.assertEqual(compiled["maps"]["M"]["hardware"], compiled["maps"]["Return"]["hardware"])
        out = evaluate(compiled)["outputs"]["O"]
        self.assertEqual(out["da"], 4 * compiled["factors"]["tipA"]["value"])

    def test_waveplates_splitting_and_attenuation(self):
        src = dict(power=100, s1=100, s2=0, s3=0)
        diagonal = bench("hwp", src, axis=Q("22.5"))["O"]
        self.assertEqual(diagonal, dict(power=100, s1=0, s2=100, s3=0))
        self.assertEqual(bench("qwp", src, axis=45)["O"]["s3"], -100)
        split = bench("pbs", diagonal)
        self.assertEqual(split["T"], dict(power=50, s1=50, s2=0, s3=0))
        self.assertEqual(split["R"], dict(power=50, s1=-50, s2=0, s3=0))
        self.assertEqual(bench("coupler", split["T"], eta=Q(4, 5))["O"]["power"], 40)
        self.assertEqual(bench("isolator", src, axis=90, eta=1)["O"]["power"], 0)
        for order, expected in (("QWP_HWP", 100), ("HWP_QWP", 0)):
            out = bench("dual", src, hwp=Q("22.5"), qwp=45, order=order)
            self.assertEqual(out["O"]["s3"], expected)

    def test_sampler_conserves_selected_power_and_aom_shifts_one_order(self):
        split = bench("sampler", {"power": 100}, reflectance=Q(1, 10), eta=Q(4, 5))
        self.assertEqual(split, {"T": {"power": 72}, "R": {"power": 8}})
        out = bench("aom", {"power": 100, "freqShift": 20}, rf=100, order=-1, eta=Q(4, 5))
        self.assertEqual(out["O"], {"power": 80, "freqShift": -80})

    def test_reject_silent_channel_loss(self):
        doc = document("space", dict(dx=10, da=20, power=10), {"length": 50})
        with self.assertRaises(ValueError):
            compile_case(doc, ["ray1@2"])


if __name__ == "__main__":
    unittest.main()
