"""Local-only inverse design from an intent and a reference STEP. No implicit asset paths."""

import shutil
import stat
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from hksop import delivery, tools
from hksop.language import core
from hksop.realization import render

from . import arrange, audit, frame, intent, modes, native, proofs, service, view


def regular(path):
    data = path.lstat()
    core.check(
        stat.S_ISREG(data.st_mode) and data.st_nlink == 1,
        "Unsafe review file " + path.name,
    )
    return path


def directory(path):
    core.check(
        not path.is_symlink() and path.is_dir(),
        "Missing or unsafe directory " + path.name,
    )
    return path


def only(path, names):
    core.check(
        {p.name for p in directory(path).iterdir()} == set(names),
        "Unexpected contents in " + path.name,
    )


def bindings(document, objects, records):
    table = []
    for entry in records["comparisons"]:
        port, field = entry["source"].split(".")
        table.append(
            dict(
                **entry,
                unit=document["units"][field],
                target=document["vectors"][port]["v"][field],
                actual=records["outputs"][port][field],
            )
        )
    names = [v["source"] for v in table]
    expected = [k + "." + v for k, row in document["vectors"].items() for v in row["v"]]
    core.check(sorted(names) == sorted(expected), "Incomplete comparison table")
    return dict(
        fields=table,
        coordinates={
            g.port: dict(
                world_mm=g.point,
                axis=g.k,
                frame_shift_mm=g.offset,
                role=g.role,
                anchor=g.anchor,
                frame=document["vectors"][g.port].get("frame", "world"),
            )
            for g in objects
        },
    )


def calculate(document, fixture):
    """Generate the same proposals on build and verify. No user-authored pose is trusted here."""
    goals, origin = intent.goals(document)
    model, batch = arrange.select(
        goals, origin, fixture.description, frame.clearance_filter(fixture)
    )
    machine, radii, order = modes.prepare(model)
    optical, links = native.Graph(document, model).build(order)
    return model, goals, origin, batch, machine, radii, order, optical, links


def summary(report):
    table = report["fields"]
    jobs = report["inventory"]
    supports = sorted(x["job"] for x in report["interfaces"].values() if x["job"])
    assembly = report["assembly"]
    rays = report["geometry"]["beams"]
    bodies = report["geometry"]["bodies"]
    metric = report["routing"]
    return dict(
        state="unknown",
        review_generated=True,
        placement_allowed=False,
        manufacturing_released=False,
        targets=len(report["coordinates"]),
        fields=len(table),
        misses=[r["source"] for r in table if not r["satisfied"]],
        stations=len(jobs),
        carriers=report["boards"],
        optical_stations=len(jobs) - len(supports),
        support_requests=supports,
        missing_optics=sorted(set(assembly["missing"]) - set(supports)),
        input_arms=len(report["controls"]),
        rank_four=sum(v["rank"] == 4 for v in report["controls"].values()),
        independent_taps=len(report["meters"]),
        beams=rays["total"],
        unresolved_beams=rays["omitted"],
        unrelated_crossings=len(metric["unrelated_crossings"]),
        input_crossings=len(metric["between_inputs"]),
        projection_only_pairs=len(metric["projection_only"]),
        internal_axial_fraction=metric["internal_axial_by_length"],
        on_board_axial_fraction=metric["on_board_axial"],
        geometric_removal_candidates=sorted(k for k, v in report["service"].items() if v["proven"]),
        frame_instances=report["frame_instances"],
        original_kit_instances=sum(bool(v.get("record")) for v in jobs.values()),
        handoff_state=report["handoff"]["state"],
        standard=len(report["handoff"]["standard"]),
        requested=report["handoff"]["requested"],
        acknowledged=report["handoff"]["acknowledged"],
        undelivered=report["handoff"]["undelivered"],
        returned=report["handoff"]["returned"],
        missing=sorted(assembly["missing"]),
        step_instances=len(assembly["instances"]),
        tube_contacts=sum(x["state"] == "contact" for x in rays["results"]),
        unknown_beam_tests=sum(x["state"] == "unknown" for x in rays["results"]),
        pairs_intersecting=sum(bool(x["intersections"]) for x in bodies["results"]),
        pairs_indeterminate=sum(bool(x["indeterminate"]) for x in bodies["results"]),
        partial_frame_displays=sorted(
            k for k, v in report["frame_display"].items() if v["failed_faces"]
        ),
        index="index.html",
        viewer="view.html",
        step="model/assembly.step",
        evidence="review.json",
    )


def readout(data):
    """Cross-check disjoint station outcomes before displaying short scalar totals.

    The review format, its full ID lists and its file fingerprints remain unchanged.
    A support request is a station. A carrier itself is a separate CAD instance.
    """
    s = data["summary"]
    ledger = data["handoff"]
    assemblies = data["assembly"]
    inventory = data["inventory"]
    interfaces = data["interfaces"]
    requests = set(s["support_requests"])
    missing = set(s["missing_optics"])
    standard = set(ledger["standard"])
    returned = set(s["returned"])
    direct = {
        k
        for k, v in interfaces.items()
        if not v["job"] and (v["proposal"] or {}).get("direct_pattern")
    }
    held = {k for k, v in inventory.items() if v["state"] == "stock_under_review"}
    original = {k for k, v in inventory.items() if v.get("asset")}
    components = {
        k.removeprefix("Station/") for k in assemblies["instances"] if k.startswith("Station/")
    }
    carriers = {k.removeprefix("Board/") for k in assemblies["instances"] if k.startswith("Board/")}
    core.check(
        carriers == interfaces.keys()
        and s["carriers"] == len(carriers) == len(direct) + len(requests)
        and {v["job"] for k, v in interfaces.items() if k not in direct} == requests
        and len(requests) == len(s["support_requests"]),
        "Carrier count, mounting pattern or support requests disagree",
    )
    groups = (standard, held, returned, missing, requests)
    core.check(
        set.union(*groups) == inventory.keys()
        and sum(map(len, groups)) == len(inventory) == s["stations"]
        and standard == {k for k, v in inventory.items() if v["state"] == "stock_pose"}
        and returned == {k for k, v in inventory.items() if v["state"] == "review_blocked"}
        and len(returned) == len(s["returned"])
        and len(missing) == len(s["missing_optics"])
        and standard | held == original
        and len(original) == s["original_kit_instances"]
        and components == original | returned
        and set(assemblies["missing"]) == missing | requests
        and len(components) + len(carriers) == s["step_instances"]
        and len(components) + len(missing) == s["optical_stations"],
        "Station outcomes disagree with the physical assembly",
    )
    core.check(
        ledger["jobs"].keys() == held | returned | missing | requests
        and len(ledger["jobs"]) == s["requested"] == s["acknowledged"] + len(s["undelivered"])
        and s["standard"] == len(standard) == len(ledger["standard"])
        and returned == {k for k, row in ledger["jobs"].items() if row["state"] == "review_blocked"}
        and set(s["undelivered"])
        == {k for k, row in ledger["jobs"].items() if row["state"] == "undelivered"},
        "Creator receipt counts disagree with the station inventory",
    )
    line = (
        f"{s['targets']} 个目标端口，{s['fields']} 个分量中 {len(s['misses'])} 项超差。"
        f"{s['stations']} 个工位包含 {s['optical_stations']} 个光学工位和 {len(requests)} 张支撑工单。"
        f"{len(carriers)} 块载板中 {len(direct)} 块有直装孔位候选，另 {len(requests)} 块需支撑或转接。"
        f"光学工位中 {len(standard)} 个直接采用标准件，{len(held)} 个原件待核，"
        f"{len(returned)} 件已回填待核，{len(missing)} 个光学缺件。"
        f"收到 Creator 回执 {s['acknowledged']}/{s['requested']}，未送达 {len(s['undelivered'])}。"
        f"{s['input_arms']} 条输入臂，{s['independent_taps']} 路独立取样，"
        f"{s['beams']} 段光束，{s['unrelated_crossings']} 处异路交叉，"
        f"{s['tube_contacts']} 对光束接触，{s['pairs_intersecting']} 对组件间相交，"
        f"{s['pairs_indeterminate']} 对组件关系未决。安装和制造均未放行。"
    )
    return dict(
        brief_zh=line,
        miss_count=len(s["misses"]),
        support_request_count=len(requests),
        direct_pattern_count=len(direct),
        stock_under_review_count=len(held),
        returned_count=len(returned),
        missing_optics_count=len(missing),
        undelivered_count=len(s["undelivered"]),
        **s,
    )


class Review:
    def __init__(self, folder, replay, progress=None):
        self.root = folder
        self.replay = replay
        self.progress = progress or (lambda message: None)

    def save(self, name, raw):
        path = self.root / name
        if isinstance(raw, str):
            raw = raw.encode("utf-8")
        if self.replay:
            core.check(
                frame.digest(regular(path)) == sha256(raw).hexdigest(),
                "Changed " + name,
            )
        else:
            with path.open("xb") as stream:
                stream.write(raw)

    def action(self, name, action, request):
        folder = self.root / name
        if self.replay:
            result = None

            def run(key, req, **options):
                nonlocal result
                core.check(
                    key == action
                    and delivery._encode(req, keep_order=True)
                    == delivery._encode(request, keep_order=True),
                    "Recomputed request differs in " + name,
                )
                result = tools.run(key, req, **options)
                return result

            receipt = delivery.verify(folder, run)
            core.check(receipt["verified"] and result is not None, "Missing replay of " + name)
        else:
            result = tools.run(action, request)
            delivery.issue(folder, action, request, result)
            if action != "assemble":
                delivery.verify(folder, tools.run)
        return result

    def physical(self, model, fixture, machine, interfaces):
        from hksop.cad import solids as cad

        self.progress("Reconciling every station with Library and Creator")
        result = self.action("checked", "assemble", machine)
        core.check("handoff" in result, "Assembly did not produce a handoff receipt")
        ledger = result["handoff"]
        core.check(
            set(machine["stations"])
            == set(result["components"])
            == set(ledger["jobs"]) | set(ledger["standard"])
            and not set(ledger["jobs"]).intersection(ledger["standard"]),
            "Incomplete station reconciliation",
        )
        self.progress("Reading back the reconciled STEP and checking finite geometry")
        data = {}

        def observe(shapes, bounds):
            data["geometry"] = audit.geometry(fixture, result, shapes, bounds)
            bores = audit.carrier_holes(cad, model.arms, result["boards"], shapes)
            feet = audit.foot_patterns(cad, model.arms, result, shapes, bounds)
            data["feet"] = feet
            data["service"] = service.service(
                model, fixture.description, result, bounds, bores, interfaces, feet
            )

        operation = render.verify if self.replay else render.build
        operation(machine, result, self.root / "model", observe=observe)
        data["assembly"] = core.loads(
            (self.root / "model" / "registration.json").read_text(encoding="utf-8")
        )
        data.update(
            library_revision=result["library_revision"],
            inventory=result["components"],
            handoff=ledger,
            boards=len(result["boards"]),
            checks=result["checks"],
            stock_gaps=result["stock_gaps"],
        )
        return result, data

    def process(self):
        from . import report

        files = {
            "intent.json",
            "fixture.step",
            "fixture.json",
            "trace",
            "steering",
            "checked",
            "model",
            "review.json",
            "index.html",
            "view.html",
            "manifest.json",
        }
        if self.replay:
            only(self.root, files)
            self.manifest()
            directory(self.root / "steering")
        else:
            (self.root / "steering").mkdir()
        source = regular(self.root / "intent.json")
        raw = core.loads(source.read_text(encoding="utf-8"))
        intent.goals(raw)
        self.progress("Reading reference STEP occurrences, datums and grid patterns")
        fixture = frame.inspect(regular(self.root / "fixture.step"))
        self.save("fixture.json", delivery._encode(fixture.description))
        self.progress("Searching module positions, joins, return paths and imaging routes")
        model, goals, origin, batch, machine, radii, order, optical, links = calculate(raw, fixture)
        self.progress("Replaying the forward trace and all independent steering responses")
        light = self.action("trace", "trace", optical)
        core.check("comparisons" in light, "Forward trace failed. Inspect the optical contract")
        controls = {}
        for k in model.arms:
            request, data = proofs.steering(model, k)
            solved = self.action("steering/" + k, "solve", request)
            controls[k] = dict(**data, rank=solved.get("rank"), reason=solved.get("reason"))
        only(self.root / "steering", model.arms)
        conditions = proofs.corrections(model, order, light)
        prescriptions = proofs.prescriptions(model, machine, links, conditions)
        meters = proofs.meter_paths(model)
        routing = service.routes(model, origin, radii)
        interfaces = service.interfaces(model, fixture.description, machine)
        result, base = self.physical(model, fixture, machine, interfaces)
        self.progress("Binding the original frame, optical assembly, spectrum and service views")
        frames, misses = view.frame_display(fixture)
        data = dict(
            format="HKSOP-BenchReview/1",
            input_sha256=frame.digest(source),
            frame_sha256=fixture.description["step_sha256"],
            frame_instances=len(frames),
            sample_origin_mm=origin,
            frame_display=misses,
            reference_names={r["id"]: r["label"] for r in frames},
            interfaces=interfaces,
            search=batch,
            routing=routing,
            realization=links,
            profile=radii,
            controls=controls,
            meters=meters,
            corrections=conditions,
            prescriptions=prescriptions,
            **bindings(raw, goals, light),
            **base,
            state="unknown",
            placement_allowed=False,
            manufacturing_released=False,
        )
        counts = summary(data)
        data["summary"] = counts
        status = readout(data)
        encoded = delivery._encode(data)
        self.save("review.json", encoded)
        data = core.loads(encoded.decode("utf-8"))
        self.save("view.html", view.page(self.root / "model", frames, data, machine, result))
        self.save("index.html", report.page(data, machine))
        only(self.root, files if self.replay else files - {"manifest.json"})
        self.manifest()
        return status

    def manifest(self):
        for folder in ("steering", "trace", "checked", "model"):
            directory(self.root / folder)
        digests = {}
        for file in sorted(self.root.rglob("*")):
            if file == self.root / "manifest.json":
                continue
            core.check(not file.is_symlink(), "Unexpected link")
            if not file.is_dir():
                digests[file.relative_to(self.root).as_posix()] = frame.digest(regular(file))
        self.save(
            "manifest.json",
            delivery._encode(
                dict(format="HKSOP-Bench/1", files=digests, manufacturing_released=False)
            ),
        )


def build(source, fixture, folder, *, progress=None):
    """Create a new immutable review. Incomplete optics and hardware remain explicit."""
    root = Path(folder)
    if root.exists() or root.is_symlink():
        raise FileExistsError(root)
    root.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=root.parent) as tmp:
        stage = Path(tmp) / "bench"
        stage.mkdir()
        for name, external in [
            ("intent.json", Path(source)),
            ("fixture.step", Path(fixture)),
        ]:
            shutil.copyfile(external, stage / name)
            core.check(
                frame.digest(stage / name) == frame.digest(external),
                "Input changed during import",
            )
        counts = Review(stage, False, progress).process()
        if root.exists() or root.is_symlink():
            raise FileExistsError(root)
        stage.rename(root)
    return dict(
        verified=False,
        **counts,
        scope="Proposal with forward replays and STEP readback. Run verify on this folder for an independent rebuild. No hardware approval.",
    )


def verify(folder, *, source=None, fixture=None, progress=None):
    """Re-synthesize and re-measure against the supplied evidence, optionally pinning both inputs."""
    root = directory(Path(folder))
    for name, external in [("intent.json", source), ("fixture.step", fixture)]:
        if external is not None:
            core.check(
                frame.digest(regular(root / name)) == frame.digest(Path(external)),
                "Different input " + name,
            )
    counts = Review(root, True, progress).process()
    return dict(
        verified=True,
        model_checked=True,
        recomputed=True,
        **counts,
        scope="Reproduction of the optical, mechanical, handoff and display records only. See misses and unresolved geometry.",
    )
