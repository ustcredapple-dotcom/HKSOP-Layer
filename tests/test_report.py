"""Offline index, including interrupted runs and user-provided error text."""

import unittest
from copy import deepcopy
from html.parser import HTMLParser

from hksop.drawing.report import render


class Page(HTMLParser):
    def __init__(self, content):
        super().__init__()
        self.links = []
        self.images = []
        self.tags = []
        self.attributes = []
        self.status = {}
        self.feed(content)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attributes.extend(name for name, _ in attrs)
        attrs = dict(attrs)
        if tag == "a":
            self.links.append(attrs["href"])
        if tag == "img":
            self.images.append(attrs["src"])
        if tag == "section":
            self.status[attrs["id"]] = attrs["data-state"]


def manifest():
    files = (
        "01-logic.svg",
        "01-trace.json",
        "02-board.svg",
        "02-scene.json",
        "03-assembly.step",
        "03-verification.json",
        "03-viewer.html",
        "request.json",
    )
    return dict(
        format="HKSOP-Realization/1",
        state="pass",
        through="assembly",
        manufacturing_released=False,
        files={name: dict(sha256="a" * 64, bytes=1234) for name in files},
        stages=[
            dict(stage="logic", state="pass", outputs=["O"], scope="working_point_only"),
            dict(stage="plan", state="pass", library_revision="test", stations=2),
            dict(
                stage="assembly",
                state="pass",
                issues=[],
                counts=dict(solid_pairs=26, beam_solid_pairs=12, beam_excluded=3),
                collisions=0,
                internal_collisions=0,
                obstructions=0,
            ),
        ],
    )


class ReviewIndex(unittest.TestCase):
    def test_relative_links_and_sections_in_execution_order(self):
        spec = manifest()
        original = deepcopy(spec)
        content = render(spec)
        page = Page(content)
        self.assertEqual(spec, original)
        self.assertEqual(content, render(spec))
        self.assertEqual(list(page.status), ["logic", "plan", "assembly", "checks"])
        self.assertEqual(page.images, ["01-logic.svg", "02-board.svg"])
        targets = {name for name in page.links if not name.startswith("#")}
        self.assertEqual(targets, set(spec["files"]) | {"manifest.json"})
        self.assertEqual(page.status["assembly"], "available")
        self.assertEqual(page.status["checks"], "pass")
        for text in ("No manufacturing release", "未经制造放行", "150%", "250%", "26", "12"):
            self.assertIn(text, content)
        self.assertNotIn("script", page.tags)
        self.assertNotIn("base64", content)
        self.assertNotIn("https://", content)

    def test_logic_only_is_not_an_assembly_pass(self):
        spec = manifest()
        spec.update(through="logic", stages=spec["stages"][:1])
        spec["files"] = {name: {} for name in ("request.json", "01-logic.svg", "01-trace.json")}
        text = render(spec)
        page = Page(text)
        self.assertEqual(page.images, ["01-logic.svg"])
        self.assertEqual(page.status["logic"], "pass")
        for key in ("plan", "assembly", "checks"):
            self.assertEqual(page.status[key], "skipped")
        self.assertIn("本次未请求此步骤", text)
        self.assertNotIn("03-", text)
        self.assertNotIn("02-", text)
        self.assertNotIn("部件间干涉", text)

    def test_preview_link_and_bilingual_controls(self):
        spec = manifest()
        spec["files"]["03-preview.png"] = {}
        content = render(spec)
        page = Page(content)
        self.assertEqual(page.images[-1], "03-preview.png")
        self.assertIn("03-preview.png", page.links)
        for control in ("english", "logic-z0", "logic-z1", "logic-z2", "plan-z2"):
            self.assertIn(f'for="{control}"', content)
            self.assertIn(f'id="{control}"', content)

    def test_early_stop_is_distinct_from_unrequested_work(self):
        spec = manifest()
        failure = dict(stage="plan", state="unknown", reason="Missing physical placement")
        spec.update(state="unknown", stages=[spec["stages"][0], failure])
        spec["files"] = {"01-logic.svg": {}, "request.json": {}}
        text = render(spec)
        page = Page(text)
        self.assertEqual(page.status["plan"], "unknown")
        self.assertEqual(page.status["assembly"], "skipped")
        self.assertIn("Missing physical placement", text)
        self.assertIn("流程未进入此步骤", text)
        self.assertNotIn("本次未请求此步骤", text)
        self.assertNotIn("03-assembly.step", text)

    def test_artifact_existence_does_not_certify_the_assembly(self):
        spec = manifest()
        spec["state"] = "fail"
        spec["stages"][-1].update(state="fail", issues=["Interference"], collisions=4)
        text = render(spec)
        page = Page(text)
        self.assertEqual(page.status["assembly"], "available")
        self.assertEqual(page.status["checks"], "fail")
        self.assertIn("Interference", text)
        self.assertIn("<dd>4</dd>", text)
        self.assertIn("03-verification.json", page.links)
        self.assertIn("03-viewer.html", page.links)

    def test_step_only_after_an_error_keeps_existing_evidence(self):
        spec = manifest()
        spec["stages"][-1] = dict(stage="assembly", state="unknown", reason="CAD unavailable")
        spec["state"] = "unknown"
        del spec["files"]["03-viewer.html"], spec["files"]["03-verification.json"]
        text = render(spec)
        page = Page(text)
        self.assertEqual(page.status["assembly"], "partial")
        self.assertEqual(page.status["checks"], "unknown")
        self.assertIn("03-assembly.step", page.links)
        self.assertIn("CAD unavailable", text)
        self.assertNotIn("03-viewer.html", text)
        self.assertNotIn("03-verification.json", text)
        self.assertNotIn("<dd>0</dd>", text)

    def test_untrusted_text_and_extra_filenames_are_inert(self):
        spec = manifest()
        hostile = '<img src="bad" onerror="alert(1)"><script>bad()</script>'
        spec["design_id"] = hostile
        spec["stages"][0]["outputs"] = [hostile]
        spec["stages"][1]["library_revision"] = hostile
        spec["stages"][2].update(reason=hostile, issues=[hostile])
        spec["files"]["javascript:bad"] = {}
        spec["files"]["../03-viewer.html"] = {}
        spec["files"][hostile] = {}
        text = render(spec)
        page = Page(text)
        self.assertNotIn(hostile, text)
        self.assertNotIn("script", page.tags)
        self.assertNotIn("onerror", page.attributes)
        self.assertIn("&lt;script&gt;", text)
        self.assertNotIn("javascript:bad", text)
        self.assertNotIn("../03-viewer.html", text)
        self.assertEqual(page.images, ["01-logic.svg", "02-board.svg"])

    def test_plan_reports_diameter_not_radius_and_keeps_repeated_visits(self):
        spec = manifest()
        record = dict(
            station="L1",
            sku="BCX10613-A",
            state="pass",
            radius_mm=1.1640182780663393,
            incidence_deg=0,
            clear_mm=6,
            projected_clear_mm=6,
            margin_mm=0.8367173170142208,
        )
        spec["stages"][1]["apertures"] = {
            "Forward": record,
            "Return": dict(
                record,
                state="fail",
                incidence_deg=45,
                projected_clear_mm=4.24264068,
                margin_mm=-0.005,
            ),
        }
        original = deepcopy(spec)
        html = render(spec)
        self.assertEqual(spec, original)
        plan = html.split('<section id="plan"', 1)[1].split("</section>", 1)[0]
        table = plan.split('<table class="apertures">', 1)[1].split("</table>", 1)[0]
        self.assertEqual(table.count('scope="col"'), 6)
        self.assertEqual(table.count('scope="row"'), 2)
        self.assertEqual(table.count("BCX10613-A"), 2)
        for value in (
            "Forward · L1",
            "Return · L1",
            "通光孔径检查",
            "Clear aperture checks",
            "光斑直径",
            "Beam diameter",
            "Projected clear diameter",
            "径向余量",
            "Radial margin",
            "2.328 mm",
            "0°",
            "45°",
            "4.243 mm",
            "+0.837 mm",
            "-0.005 mm",
            'class="badge pass"',
            'class="badge fail"',
        ):
            self.assertIn(value, table)
        self.assertNotIn("1.164 mm", table)
        self.assertIn("1/e²", plan)
        self.assertEqual(table.count('class="metric"'), 8)
        self.assertNotIn("02-apertures.json", Page(html).links)

    def test_missing_apertures_and_invalid_values_never_create_a_passing_row(self):
        spec = manifest()
        plan = spec["stages"][1]
        self.assertNotIn("table", Page(render(spec)).tags)
        for missing in (None, {}):
            plan["apertures"] = missing
            self.assertIn("No aperture data available", render(spec))
        plan["apertures"] = {
            "M1": None,
            "M2": {"state": "pass", "radius_mm": None, "projected_clear_mm": float("nan")},
            "M3": {"state": "unknown", "margin_mm": -1e-7, "incidence_deg": False},
            "M4": {"state": "fail", "margin_mm": 0},
        }
        table = render(spec).split("<tbody>", 1)[1].split("</tbody>", 1)[0]
        self.assertEqual(table.count('class="badge unknown"'), 3)
        self.assertEqual(table.count('class="badge fail"'), 1)
        self.assertNotIn('class="badge pass"', table)
        for value in ("None", "nan", "False", "-0 mm"):
            self.assertNotIn(value, table)
        self.assertIn("—", table)
        self.assertIn("-1e-07 mm", table)
        self.assertIn(">0 mm</td>", table)

    def test_plan_links_are_limited_to_declared_siblings_even_after_early_stop(self):
        spec = manifest()
        spec["stages"] = spec["stages"][:1]
        spec["files"] = {"selection.json": {}, "../resolved.json": {}, "sub/02-apertures.json": {}}
        page = Page(render(spec))
        self.assertIn("selection.json", page.links)
        self.assertNotIn("resolved.json", page.links)
        self.assertNotIn("02-apertures.json", page.links)
        spec["files"].update({"resolved.json": {}, "02-apertures.json": {}})
        html = render(spec)
        plan = html.split('<section id="plan"', 1)[1].split("</section>", 1)[0]
        self.assertCountEqual(
            Page(plan).links, ["02-apertures.json", "selection.json", "resolved.json"]
        )
        self.assertIn("候选与重排历史", plan)
        self.assertIn("Full review input", plan)

    def test_aperture_identifiers_and_invalid_status_cannot_inject_markup(self):
        spec = manifest()
        attack = '</th><script>alert(1)</script><a href="bad">'
        spec["stages"][1]["apertures"] = {
            attack: {"station": attack, "sku": attack, "state": attack, "radius_mm": attack}
        }
        html = render(spec)
        page = Page(html)
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("script", page.tags)
        self.assertNotIn("bad", page.links)
        self.assertNotIn(attack, html)
