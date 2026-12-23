"""Synthetic output contracts. Local regression needs no external fixture or kit."""

import io
import json
import math
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from hksop import delivery, tools
from hksop.bench import arrange, bundle, intent, modes, native, proofs, routing, service, view
from hksop.bench.paths import retrace
from hksop.bench.units import Parts
from hksop.cli import main
from hksop.language import core
from hksop.library import mounts


def target(wave=632, point=(425, 200, 75), direction=(1, 0, 0), **params):
    return dict(
        v=dict(zip(("x", "y", "z", "kx", "ky", "kz"), point + direction, strict=True))
        | {"lambda": wave}
        | params,
        frame="world",
        anchor="focus",
    )


def contract(**rows):
    return mounts.exact(
        dict(
            format=core.FORMAT,
            id="Example",
            mode="intent",
            root="Design",
            units=intent.UNITS,
            vectors=rows,
            maps={"Design": {"op": "unknown", "in": [], "out": list(rows)}},
        )
    )


def board():
    return dict(size_mm=[450, 300, 12], origin_mm=[12.5, 12.5], pitch_mm=25, hole_diameter_mm=6)


def plane():
    return dict(
        plates=["plate"],
        occurrences={
            "plate": dict(
                bounds_mm=[0.0, 0.0, -12.0, 800.0, 650.0, 0.0],
                grids=[
                    dict(
                        step_mm=[25, 25],
                        diameter_mm=6,
                        xy_mm=[
                            (12.5 + i * 25, 12.5 + j * 25) for i in range(32) for j in range(26)
                        ],
                    )
                ],
            )
        },
    )


class Contract(unittest.TestCase):
    def test_shift_frame_and_unambiguous_reverse_bundles(self):
        doc = contract(Start=target(), Back=target(direction=(-1, 0, 0)))
        for row in doc["vectors"].values():
            row["frame"] = "sample"
        doc["meta"] = {"sample_origin_table_mm": [8, 20, -40], "port_roles": {"Back": "return"}}
        goals, origin = intent.goals(doc)
        self.assertEqual(goals[0].point, (433, 220, 35))
        self.assertEqual(origin, (8, 20, -40))
        (joint,) = intent.cluster(goals)
        self.assertEqual(joint.returns["Start"].port, "Back")
        self.assertEqual(retrace(*goals, 250), (683, 220, 35))
        doc["vectors"]["Back"]["v"]["lambda"] = 492
        with self.assertRaisesRegex(ValueError, "opposite"):
            intent.cluster(intent.goals(doc)[0])

    def test_unsupported_frames_modes_units_and_roles_remain_errors(self):
        def reject(row):
            with self.assertRaises(ValueError):
                intent.goals(contract(Focus=row))

        reject(dict(target(), frame="undefined"))
        reject(target(qRe=1))
        reject(target(qTRe=1, qTIm=9))
        reject(target(qRe=0, qIm=-4))
        reject(target(direction=(1, 1, 0)))
        reject(target(wave=-1))
        doc = contract(A=target())
        doc["units"]["x"] = "cm"
        with self.assertRaises(ValueError):
            intent.goals(doc)
        doc = contract(A=target())
        doc["meta"] = {"port_roles": {"A": "unmapped"}}
        with self.assertRaisesRegex(ValueError, "deliver"):
            intent.goals(doc)

    def test_reciprocal_loop_uses_the_same_input_and_does_not_hide_q_residual(self):
        doc = contract(
            R=target(qRe=12, qIm=2100),
            G=target(515, qRe=10, qIm=2200),
            R_ret=target(direction=(-1, 0, 0), qRe=212, qIm=2100),
            G_ret=target(515, direction=(-1, 0, 0), qRe=210.1, qIm=2200),
        )
        goals, origin = intent.goals(doc)
        model, search = arrange.select(goals, origin, plane())
        machine, profile, order = modes.prepare(model)
        req, links = native.Graph(doc, model).build(order)
        result = tools.run("trace", req)
        self.assertEqual(len(result["comparisons"]), 36)
        self.assertEqual(len(search), 1)
        self.assertEqual(len(model.arms), 2)
        self.assertEqual(len({x["source"] for x in links["routes"].values()}), 2)
        self.assertEqual(len({s for s in model.stations if s.endswith("_join")}), 1)
        self.assertEqual(sum(not x["satisfied"] for x in result["comparisons"]), 1)
        needed = proofs.corrections(model, order, result)
        self.assertIn("Unmatched", self.decorate(needed, model, machine, links))
        self.assertTrue(all(not row["implemented"] for row in needed.values()))
        for arm in model.arms:
            spec, proof = proofs.steering(model, arm)
            self.assertGreater(proof["mirror_spacing_mm"], 0)
            self.assertEqual(tools.run("solve", spec)["rank"], 4)
        read = proofs.meter_paths(model)
        self.assertEqual(len({v["detector"] for v in read.values()}), 2)
        self.assertTrue(
            all(v["specular_error"] < 1e-6 and v["measured_power"] is None for v in read.values())
        )
        self.assertEqual(len(profile), len(machine["beams"]))
        quality = service.routes(model, origin, profile)
        self.assertEqual(quality["on_board_axial"], 1.0)
        self.assertFalse(quality["between_inputs"])

    def decorate(self, needed, model, machine, links):
        stock = proofs.prescriptions(model, machine, links, needed)
        key = next(iter(needed.values()))["station"]
        self.assertTrue(stock[key]["corrections"])
        return machine["stations"][key]["reason"]

    def test_out_of_range_vertical_fold_is_submitted_instead_of_filtered_out(self):
        doc = contract(Vertical=target(point=(410, 200, 575), direction=(0, 0, 1)))
        goals, origin = intent.goals(doc)
        model, _ = arrange.select(goals, origin, plane())
        machine, _, order = modes.prepare(model)
        graph, _ = native.Graph(doc, model).build(order)
        self.assertTrue(all(r["satisfied"] for r in tools.run("trace", graph)["comparisons"]))
        result = tools.run("assemble", machine)
        key = next(k for k in model.stations if k.endswith("_exit"))
        job = result["handoff"]["jobs"][key]
        self.assertEqual(abs(job["settings"]["pitch"]), 45)
        self.assertFalse(job["installed"])
        self.assertIn("travel", job["reason"])

    def test_only_unsupported_carrier_requests_a_mechanical_interface(self):
        from hksop.bench.units import plate

        p = Parts()
        p.boards["Base"] = plate((0, 0, 12), 100, 100, 0)
        p.boards["Raised"] = plate((125, 0, 52), 100, 100, 0)
        p.boards["Turned"] = plate((400, 100, 12), 100, 100, 20)
        machine = dict(boards=p.boards, stations={}, ports={}, beams=[])
        mapping = service.interfaces(p, plane(), machine)
        self.assertIsNone(mapping["Base"]["job"])
        raised = mapping["Raised"]
        self.assertEqual(raised["proposal"]["gap_mm"], 40)
        self.assertEqual(raised["center_mm"], (175, 50, 40))
        self.assertFalse(mapping["Turned"]["proposal"]["direct_pattern"])
        self.assertEqual(len(machine["stations"]), 2)
        result = tools.run("assemble", machine)
        self.assertEqual(result["handoff"]["acknowledged"], 2)
        request = result["wishes"][raised["job"]]
        self.assertEqual(request["station_spec"]["kind"], "carrier_adapter")
        self.assertFalse(result["handoff"]["returned"])
        self.assertEqual(request["station_spec"]["center_mm"], [175, 50, 40])

    def test_different_terminal_and_modulator_families_are_not_interchangeable(self):
        from hksop.realization import inventory

        for kind, record, reason in [
            ("detector", "new-beam-dump", "terminal"),
            ("dump", "new-pd", "terminal"),
            ("aom", "new-isolator", "modulator"),
            ("sampler", "new-pbs-05", "splitter"),
        ]:
            with self.subTest(kind=kind), self.assertRaisesRegex(core.Unknown, reason):
                inventory._kit(
                    "Device", dict(kind=kind, record=record), {}, {}, (None, {}, {}, set())
                )

    def test_axis_complements_and_finite_parallel_segments(self):
        end = (10, 0, 0)
        start = (0, 0, 0)
        self.assertEqual(arrange.separation(start, end, (5, 0, 0), (5, 2, 0))[0], 0)
        self.assertAlmostEqual(arrange.separation(start, end, (3, 4, 0), (12, 4, 0))[0], 4)
        self.assertAlmostEqual(
            arrange.separation(start, end, (14, 3, 0), (13, 4, 0))[0], math.sqrt(24.5)
        )
        self.assertFalse(arrange.clips(start, end, (12, -1, -1, 14, 1, 1)))
        self.assertTrue(arrange.clips(start, end, (12, -1, -1, 14, 1, 1), 2.1))

    def test_nominal_mode_cannot_be_chosen_independently_per_order(self):
        direction = (math.cos(0.002), math.sin(0.002), 0)
        doc = contract(
            D=target(freqShift=0, qRe=-3, qIm=20),
            X=target(point=(425, 202, 75), direction=direction, freqShift=80, qRe=-4, qIm=22),
        )
        goals, _ = intent.goals(doc)
        (group,) = intent.cluster(goals)
        model = routing.delivery(group, 1, (0, 1, 0), 200, (-1, 0, 0), 100, (1,), 100, 240)
        _, _, order = modes.prepare(model)
        self.assertEqual(order[0]["mode_in"], order[1]["mode_in"])
        req, links = native.Graph(doc, model).build(order)
        response = tools.run("trace", req)
        self.assertEqual(len(links["rf"]), 1)
        self.assertEqual(response["outputs"]["X"]["freqShift"], 80)
        self.assertTrue(proofs.corrections(model, order, response))

    def test_clip_is_not_a_clear_aperture_certificate(self):
        model = Parts()
        a = model.place("M", "mirror", (0, 0, 0), diameter_mm=12)
        spec = dict(
            stations=model.stations,
            beams=[
                {
                    "id": "a",
                    "from": a[0],
                    "to": "end",
                    "start_mm": [0, 0, 0],
                    "end_mm": [1, 0, 0],
                    "radius_mm": 5,
                }
            ],
        )
        links = dict(routes={}, rf={}, normals={"M": [0.5, math.sqrt(0.75), 0]})
        row = proofs.prescriptions(model, spec, links, {})["M"]
        self.assertTrue(row["possible_clipping"])
        self.assertFalse(row["clear_aperture_confirmed"])
        self.assertIn("footprint", model.stations["M"]["reason"])

    def test_local_viewer_text_is_not_executable(self):
        value = {"a": '</script><img src="x">&'}
        dumped = view.safe_json(value)
        self.assertNotIn("<", dumped)
        self.assertNotIn("&", dumped)
        self.assertEqual(json.loads(dumped), value)

    def test_invalid_intent_does_not_leave_partial_output(self):
        with tempfile.TemporaryDirectory() as folder:
            parent = Path(folder)
            source = parent / "source.json"
            source.write_text("{}")
            fixture = parent / "blank.step"
            fixture.write_bytes(b"")
            dest = parent / "candidate"
            with redirect_stderr(io.StringIO()):
                self.assertEqual(
                    main(["bench", str(source), "--frame", str(fixture), "--bundle", str(dest)]), 2
                )
            self.assertFalse(dest.exists())
            dest.mkdir()
            with self.assertRaises(FileExistsError):
                bundle.build(source, fixture, dest)


class Readout(unittest.TestCase):
    def setUp(self):
        # Two optical stations already have kit CAD, one requires a camera,
        # one has a held return. Only one of the three carriers needs a support.
        self.data = dict(
            summary=dict(
                targets=2,
                fields=14,
                misses=["A.x"],
                stations=5,
                optical_stations=4,
                carriers=3,
                step_instances=6,
                original_kit_instances=2,
                standard=1,
                returned=["Fold"],
                missing_optics=["Camera"],
                support_requests=["Riser"],
                requested=4,
                acknowledged=4,
                undelivered=[],
                input_arms=1,
                independent_taps=1,
                beams=8,
                unrelated_crossings=0,
                tube_contacts=1,
                pairs_intersecting=0,
                pairs_indeterminate=1,
            ),
            inventory=dict(
                Inlet=dict(state="stock_pose", asset={"role": "step"}),
                Tap=dict(state="stock_under_review", asset={"role": "step"}),
                Fold=dict(state="review_blocked"),
                Camera=dict(state="needs_design"),
                Riser=dict(state="needs_design"),
            ),
            interfaces=dict(
                A=dict(job=None, proposal=dict(direct_pattern=True)),
                B=dict(job=None, proposal=dict(direct_pattern=True)),
                C=dict(job="Riser", proposal=None),
            ),
            assembly=dict(
                instances={
                    k: {}
                    for k in (
                        "Board/A",
                        "Board/B",
                        "Board/C",
                        "Station/Inlet",
                        "Station/Tap",
                        "Station/Fold",
                    )
                },
                missing={"Camera": "missing", "Riser": "support"},
            ),
            handoff=dict(
                standard=["Inlet"],
                jobs=dict(
                    Tap=dict(state="needs_design"),
                    Fold=dict(state="review_blocked"),
                    Camera=dict(state="needs_design"),
                    Riser=dict(state="needs_design"),
                ),
            ),
        )

    def test_carriers_are_distinct_from_requests_and_returns(self):
        r = bundle.readout(self.data)
        self.assertEqual(r["support_request_count"], 1)
        self.assertEqual(r["direct_pattern_count"], 2)
        self.assertEqual(r["stock_under_review_count"], 1)
        self.assertEqual(r["returned_count"], 1)
        self.assertEqual(r["missing_optics_count"], 1)
        self.assertIn("3 块载板中 2 块有直装孔位候选，另 1 块需支撑或转接", r["brief_zh"])
        self.assertEqual(r["support_requests"], ["Riser"])
        self.assertNotIn("brief_zh", self.data["summary"])

    def test_same_totals_do_not_cover_a_wrong_carrier_or_missing_station(self):
        entries = self.data["assembly"]["instances"]
        entries["Board/D"] = entries.pop("Board/A")
        with self.assertRaisesRegex(ValueError, "Carrier count"):
            bundle.readout(self.data)
        entries["Board/A"] = entries.pop("Board/D")
        entries["Station/Camera"] = entries.pop("Station/Tap")
        with self.assertRaisesRegex(ValueError, "Station outcomes"):
            bundle.readout(self.data)

    def test_no_receipt_must_remain_visible_in_counts(self):
        self.data["handoff"]["jobs"]["Riser"]["state"] = "undelivered"
        with self.assertRaisesRegex(ValueError, "receipt counts"):
            bundle.readout(self.data)
        self.data["summary"].update(acknowledged=3, undelivered=["Riser"])
        reply = bundle.readout(self.data)
        self.assertEqual(reply["undelivered_count"], 1)
        self.assertIn("3/4，未送达 1", reply["brief_zh"])

    def test_a_displayed_carrier_without_a_job_needs_a_matched_pattern(self):
        self.data["interfaces"]["B"]["proposal"]["direct_pattern"] = False
        with self.assertRaisesRegex(ValueError, "Carrier count"):
            bundle.readout(self.data)


@unittest.skipUnless(find_spec("OCP"), "Only the CAD extra needs a STEP kernel")
class LocalReview(unittest.TestCase):
    def setUp(self):
        from hksop.cad import solids as cad

        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        path = Path(work.name)
        self.root = path / "candidate"
        self.step = path / "test.step"
        cad.export({"plate": cad.board(board())}, self.step)
        self.source = path / "out.json"
        self.source.write_text(core.dumps(contract(R=target())), encoding="utf-8")
        env = patch.dict(os.environ, HKSOP_HOME=str(path / "private"))
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("HKSOP_LIBRARY", None)
        self.result = bundle.build(self.source, self.step, self.root)

    def test_missing_library_preserves_all_jobs_without_fictitious_devices(self):
        r = self.result
        self.assertEqual(r["original_kit_instances"], 0)
        self.assertEqual(r["requested"], r["stations"])
        self.assertEqual(r["acknowledged"], r["requested"])
        self.assertEqual(len(r["missing"]), r["stations"])
        self.assertFalse(r["manufacturing_released"])
        self.assertEqual(r["step_instances"], r["carriers"])
        self.assertNotIn("SCENE_DATA", (self.root / "view.html").read_text(encoding="utf-8"))
        self.assertIn("未取得原件", (self.root / "index.html").read_text(encoding="utf-8"))
        check = bundle.verify(self.root, fixture=self.step, source=self.source)
        self.assertTrue(check["recomputed"] and check["model_checked"])
        self.assertEqual(check["brief_zh"], r["brief_zh"])
        self.assertEqual(check["support_request_count"], len(check["support_requests"]))
        self.assertEqual(
            check["carriers"], check["direct_pattern_count"] + check["support_request_count"]
        )
        self.assertEqual(check["state"], "unknown")
        self.assertFalse(check["placement_allowed"])

    def test_refingerprint_cannot_hide_a_changed_report(self):
        (self.root / "index.html").write_text("pass", encoding="utf-8")
        self.refresh()
        with self.assertRaisesRegex(ValueError, "Changed index.html"):
            bundle.verify(self.root)

    def test_forged_input_or_view_and_unlisted_file_fail(self):
        with self.assertRaisesRegex(ValueError, "Different input"):
            bundle.verify(self.root, fixture=self.source)
        file = self.root / "extra"
        file.write_text("unlisted")
        with self.assertRaisesRegex(ValueError, "Unexpected contents"):
            bundle.verify(self.root)
        file.unlink()
        (self.root / "view.html").write_text("empty")
        with self.assertRaisesRegex(ValueError, "Changed manifest"):
            bundle.verify(self.root)

    def test_swapping_out_a_whole_steering_bundle_is_detected(self):
        first = next((self.root / "steering").iterdir())
        shutil.rmtree(first)
        request = core.loads((self.root / "trace" / "request.json").read_text())
        delivery.issue(first, "trace", request, tools.run("trace", request))
        self.refresh()
        with self.assertRaisesRegex(ValueError, "Recomputed request differs"):
            bundle.verify(self.root)

    def refresh(self):
        (self.root / "manifest.json").unlink()
        bundle.Review(self.root, False).manifest()
