"""Local STEP readback of a returned adjustable board. No CAD or paths in a mapping."""

import math
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory

from hksop.engine import board
from hksop.language import core
from hksop.library import module, mounts, records
from hksop.realization import geometry, scene
from hksop.storage import library


def _routes(request, result, optics):
    heights = request.get("port_heights_mm", {})
    height = result["placement"]["height_mm"]
    rays = []
    visits = {k: {} for k in optics}
    for edge in result["routes"]:
        core.check(len(edge["points_mm"]) == 2, "Each physical segment needs explicit endpoints")
        ray = dict(id=edge["id"], radius_mm=edge["radius_mm"], exclude=[])
        for endpoint, which, visit, point in zip(
            ("start_mm", "end_mm"),
            ("from", "to"),
            ("outgoing", "incident"),
            edge["points_mm"],
            strict=True,
        ):
            name = edge[which]
            ray[endpoint] = [*point, heights.get(name, height)]
            if name in optics:
                ray["exclude"].append(optics[name])
                core.check(visit not in visits[name], "Ambiguous optical visit at " + name)
                visits[name][visit] = ray
        core.check(ray["radius_mm"] > 0, "A positive beam radius is required for every segment")
        rays.append(ray)
    return rays, visits


def _read_packages(cad, folders, result):
    shapes = {}
    info = {}
    optics = {}
    for folder in folders:
        req = library.read_module(folder)
        meta = req["document"]["meta"]
        data = meta["mount"]
        wish = data["wish"]
        name = wish["station"]
        pos = result["placement"]["stations"][name]
        bound = pos["mount"]
        core.check(
            name not in info
            and bound["state"] == "installed_nominal"
            and bound["mapping_sha256"] == mounts.fingerprint(req),
            "Unbound or changed module: " + name,
        )
        path = Path(folder) / module.STEP_NAME
        parts = cad.assembly_parts(path)
        core.check(
            module.step_info(path) == bound["step"]
            and parts.keys() == mounts.part_names(data["solution"]),
            "Unexpected mount components at " + name,
        )
        x, y = pos["anchor_mm"]
        pose = [[1, 0, 0, x], [0, 1, 0, y], [0, 0, 1, 0], [0, 0, 0, 1]]
        for label, shape in parts.items():
            shapes[name + "/" + label] = cad.transform(shape, pose)
        optics[name] = name + ("/Front25" if wish["kind"] == "mirror" else "/Blank25")
        info[name] = dict(
            pose=pose,
            step=bound["step"],
            mapping_sha256=bound["mapping_sha256"],
            normal=bound["normal"],
            holes_mm=pos["holes_mm"],
            target_mm=wish["target_mm"],
        )
    return shapes, info, optics


def _registered(cad, result, shapes, info, optics):
    """Bring in other, properly registered, central seats on the same board."""
    needed = {
        x["id"]: x["kind"] for x in result["parts"] if x["kind"] != "port" and x["id"] not in info
    }
    if not needed:
        return {}
    root = library.attached()
    board.require(root is not None, "Attach a verified Library for the remaining stations")
    revision, index, _ = library.read(root)
    blocked = records.blockers(index)
    saved = {}
    occupied = set()
    setup = result["placement"]
    for name, kind in needed.items():
        pos = setup["stations"][name]
        spec = {k: pos[k] for k in ("record", "anchor_mm", "yaw_deg")}
        row = scene._kit(name, spec, index, blocked)
        optical = row["optical"]
        board.require(optical, "No STEP-bound optical member at " + name)
        board.require(
            kind in {"mirror", "lens", "qwp", "hwp"} and row["kind"] in scene._KINDS[kind],
            "Need a registered central mirror or through seat at " + name,
        )
        physics = index[row["record"]]["physics"]
        allowed = physics.get("candidate_operations", [])
        board.require(
            "kit_map" not in physics and (not allowed or "bench_" + kind in allowed),
            "A specialized transfer requires its own realization at " + name,
        )
        interface = row["interface"]
        center = board._position(row, interface["opticalCenterMm"]) + [
            board.number(interface["opticalAxisHeightMm"])
        ]
        board._mount(row, setup["board"], occupied)
        core.check(
            math.dist(center, pos["center_mm"] + [pos["height_mm"]]) < 1e-5
            and sorted(row["holes_mm"]) == sorted(pos["holes_mm"]),
            "Library installation differs at " + name,
        )
        matrix = scene.transform(*row["anchor_mm"], row["yaw_deg"])
        row.update(matrix=matrix, center_mm=center)
        _, pieces = geometry.load(dict(stations=[row], board=setup["board"], beams=[]), root, cad)
        optics[name] = name + ".glass"
        core.check(
            optics[name] in pieces and not shapes.keys() & pieces.keys(),
            "Invalid optical registration for " + name,
        )
        shapes.update(pieces)
        saved[name] = dict(
            record=row["record"],
            revision=row["revision"],
            library_revision=revision,
            step_sha256=row["asset"]["sha256"],
            pose=matrix,
            holes_mm=row["holes_mm"],
            optical=optical,
            center_mm=center,
            kind=kind,
            interface=interface,
            yaw_deg=row["yaw_deg"],
            id=name,
        )
    return saved


def _check_standard(row, rays):
    def direction(ray):
        return mounts.unit([b - a for a, b in zip(ray["start_mm"], ray["end_mm"], strict=True)])

    incoming = rays["incident"]
    outgoing = rays["outgoing"]
    core.check(
        max(math.dist(row["center_mm"], p) for p in (incoming["end_mm"], outgoing["start_mm"]))
        < 1e-5,
        "Noncentral light on registered seat",
    )
    row["radius_mm"] = max(incoming["radius_mm"], outgoing["radius_mm"])
    core.check(
        row["radius_mm"] <= row["optical"]["clear_radius_mm"], "Registered aperture exceeded"
    )
    (predicted,) = scene._directions(row, row["kind"], direction(incoming))
    core.check(math.dist(direction(outgoing), predicted) < 1e-7, "Wrong exit from registered seat")
    del row["interface"]


def _check_station(cad, after, name, item, optic, visit, grid):
    holes = cad.mounting_holes(after[name + "/Foot50"])
    expected = sorted(
        (round(x, 6), round(y, 6), float(mounts.FOOT_BORE) / 2) for x, y in item["holes_mm"]
    )
    core.check(
        holes == expected and all((x, y) in grid for x, y, _ in holes),
        "STEP foot does not register on the board at " + name,
    )
    faces = cad.disk_faces(after[optic], 12.7)
    core.check(
        len(faces) == 2 and abs(math.dist(faces[0][0], faces[1][0]) - 6) < 1e-6,
        "Wrong optical blank at " + name,
    )
    pt, n = min(faces, key=lambda f: math.dist(f[1], item["normal"]))
    core.check(
        math.dist(pt, item["target_mm"]) <= 1e-6 and math.dist(n, item["normal"]) <= 1e-8,
        "STEP centre or normal error at " + name,
    )
    incoming = visit["incident"]
    outgoing = visit["outgoing"]
    core.check(
        max(math.dist(pt, ray) for ray in (incoming["end_mm"], outgoing["start_mm"])) <= 1e-6,
        "Surface misses the beam at " + name,
    )
    ki = mounts.unit([v - u for u, v in zip(incoming["start_mm"], pt, strict=True)])
    ko = mounts.reflect(ki, n) if optic.endswith("/Front25") else ki
    target = outgoing["end_mm"]
    hit = [u + math.dist(pt, target) * v for u, v in zip(pt, ko, strict=True)]
    residual = math.dist(hit, target)
    core.check(residual <= 1e-5 and mounts.dot(ki, n) < 0, "Missed outgoing station at " + name)
    item.update(
        actual_center_mm=pt,
        actual_normal=n,
        actual_outgoing=ko,
        next_mm=target,
        miss_mm=residual,
        step_holes_mm=[list(h[:2]) for h in holes],
    )


def build(request, result, folders, output):
    """Export only complete, registered assemblies and read back the same emitted STEP."""
    core.check(
        result.get("state") == "pass" and not result.get("wishes") and folders,
        "Return all mount packages and resolve the layout before STEP export",
    )
    result = mounts.exact(result)
    source = {k: v for k, v in request.items() if k != "modules"}
    core.check(
        mounts.fingerprint(source) == result.get("source_sha256"),
        "Layout no longer matches this drawing",
    )
    spec = request.get("placement", {}).get("board", {})
    core.check(
        "size_mm" in spec and "hole_diameter_mm" in spec,
        "Supply placement.board.size_mm (including thickness) and hole_diameter_mm",
    )
    spec = scene.board_spec(mounts.exact({**result["placement"]["board"], **spec}))
    core.check(
        mounts.BOARD_SHANK <= spec["hole_diameter_mm"] <= float(mounts.FOOT_BORE),
        "Board bore outside the Foot50 mounting range",
    )
    result["placement"]["board"] = spec
    output = Path(output)
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    try:
        from hksop.cad import solids as cad
    except ImportError as exc:
        raise ValueError("STEP assembly requires the cad extra") from exc
    output.parent.mkdir(parents=True, exist_ok=True)
    with cad.kernel(), TemporaryDirectory(dir=output.parent) as temp:
        folder = Path(temp) / "assembly"
        folder.mkdir()
        shapes, info, optics = _read_packages(cad, folders, result)
        registered = _registered(cad, result, shapes, info, optics)
        rays, visits = _routes(request, result, optics)
        core.check(
            all(set(v) == {"incident", "outgoing"} for v in visits.values()),
            "One visit per central station required",
        )
        for name, row in registered.items():
            _check_standard(row, visits[name])
        shapes["Board"] = cad.board(spec)
        path = folder / "assembly.step"
        cad.export(shapes, path)
        check = cad.verify(shapes, path, rays)
        core.check(
            check["state"] == "pass",
            "STEP audit failed: "
            + str(
                check["issues"]
                or check["collisions"]
                or check["internal_collisions"]
                or check["obstructions"]
            ),
        )
        after = cad.assembly_parts(path, allow_groups=bool(registered))
        grid = {
            (x, y)
            for x, y, r in cad.mounting_holes(after["Board"], base=-spec["size_mm"][2])
            if abs(2 * r - spec["hole_diameter_mm"]) < 1e-5
        }
        for name, item in info.items():
            _check_station(cad, after, name, item, optics[name], visits[name], grid)
        with path.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        record = dict(
            state="pass",
            scope="Nominal board, installed STEP shapes, static envelopes and central rays only",
            source_sha256=result["source_sha256"],
            step_sha256=digest,
            stations=info,
            board=spec,
            registered=registered,
            beams=rays,
            geometry=check,
            manufacturing_released=False,
        )
        (folder / "verification.json").write_text(core.dumps(record) + "\n", encoding="utf-8")
        if output.exists() or output.is_symlink():
            raise FileExistsError(output)
        folder.rename(output)
    return dict(
        state="pass", step_sha256=digest, stations=sorted(optics), manufacturing_released=False
    )


def build_review(request, result, folders, output):
    """Return held models to their board datums. Never promote a review to an installation."""
    from hksop.library import review

    if not folders and result.get("handoff", {}).get("returned"):
        with TemporaryDirectory() as tmp:
            staged = []
            for name in result["handoff"]["returned"]:
                prefix = "review-" + mounts.fingerprint(result["wishes"][name])
                station = Path(tmp) / prefix
                station.mkdir()
                for suffix, filename in ((".json", review.REPORT), (".step", review.STEP)):
                    (station / filename).write_bytes(result.artifacts[prefix + suffix])
                staged.append(station)
            return build_review(request, result, staged, output)

    core.check(
        result.get("placement") and result.get("state") != "fail" and folders,
        "Resolve layout conflicts and return original reviews first",
    )
    result = mounts.exact(result)
    source = {k: v for k, v in request.items() if k != "modules"}
    core.check(
        mounts.fingerprint(source) == result["source_sha256"],
        "Layout no longer matches the drawing",
    )
    spec = scene.board_spec(mounts.exact(request["placement"]["board"]))
    result["placement"]["board"] = spec
    output = Path(output)
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    try:
        from hksop.cad import solids as cad
    except ImportError as exc:
        raise ValueError("Review STEP requires the cad extra") from exc
    output.parent.mkdir(parents=True, exist_ok=True)
    with cad.kernel(), TemporaryDirectory(dir=output.parent) as temp:
        folder = Path(temp) / "board-review"
        folder.mkdir()
        shapes, info, optics = {}, {}, {}
        for folder_in in folders:
            doc = review.read(folder_in)
            name = doc["wish"]["station"]
            bound = result["placement"]["stations"][name]["mount"]
            core.check(
                name not in info
                and bound["state"] == "review_blocked"
                and bound["mapping_sha256"] == mounts.fingerprint(doc),
                "Unbound or changed review",
            )
            solution = doc["solution"]
            revision, _ = review.assets(solution, library.attached())
            pose = scene.transform(*doc["wish"]["anchor_mm"], 0)
            parts = cad.assembly_parts(Path(folder_in) / review.STEP)
            for key, shape in parts.items():
                shapes[name + "/" + key] = cad.transform(shape, pose)
            optics[name] = name + "/MIRROR_D25p4_T6_NOMINAL"
            core.check(optics[name] in shapes, "Original nominal blank missing")
            info[name] = dict(
                library_revision=revision,
                step=doc["step"],
                pose=pose,
                blocks=solution["blocks"],
                normal=solution["normal"],
                center_mm=solution["center_mm"],
                target_mm=solution["target_mm"],
                height_error_mm=solution["height_error_mm"],
                placement_allowed=False,
                issues=solution["issues"],
            )
        core.check(
            set(info) == result["wishes"].keys(), "Return every pending review before board export"
        )
        registered = _registered(cad, result, shapes, info, optics)
        rays, _ = _routes(request, result, optics)
        shapes["Board"] = cad.board(spec)
        path = folder / "review-board.step"
        cad.export(shapes, path)
        audit = cad.verify(shapes, path, rays, intersection_issue=review.intersection_issue)
        core.check(not audit["issues"], "Incomplete review STEP readback: " + str(audit["issues"]))
        after = cad.assembly_parts(path, allow_groups=bool(registered))
        grid = {
            (x, y)
            for x, y, r in cad.mounting_holes(after["Board"], base=-spec["size_mm"][2])
            if abs(2 * r - spec["hole_diameter_mm"]) < 1e-5
        }
        for name, item in info.items():
            faces = cad.disk_faces(after[optics[name]], 12.7)
            core.check(len(faces) == 2, "Original mirror faces missing")
            pt, n = min(faces, key=lambda f: math.dist(f[1], item["normal"]))
            core.check(
                math.dist(pt, item["center_mm"]) < 1e-6 and math.dist(n, item["normal"]) < 1e-8,
                "Review changed the registered optical pose",
            )
            keys = (
                "LX7_post",
                "Yaw_H12p5",
                "Yaw_POST-H12",
                "H25",
                "H12p5-B4-R3",
                "Yaw_AI21D-L",
                "Yaw_AI21-D-R1-L",
            )
            (foot,) = [after[name + "/" + k] for k in keys if name + "/" + k in after]
            holes = {(x, y) for x, y, r in cad.mounting_holes(foot) if abs(r - 3.2) < 1e-5}
            expected = {
                tuple(round(float(x), 6) for x in h)
                for h in result["placement"]["stations"][name]["holes_mm"]
            }
            core.check(
                len(holes) == 4 and holes == expected and holes <= grid,
                "Incorrect original board footprint",
            )
            item.update(
                actual_center_mm=pt, actual_normal=n, step_holes_mm=[list(q) for q in sorted(holes)]
            )
        with path.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        report = dict(
            state="blocked",
            board=spec,
            stations=info,
            registered=registered,
            beams=rays,
            source_sha256=result["source_sha256"],
            step_sha256=digest,
            geometry=audit,
            placement_allowed=False,
            manufacturing_released=False,
            scope="Held board review. Verify each returned body with Creator. No stock admission.",
        )
        (folder / "review-board.json").write_text(core.dumps(report) + "\n", encoding="utf-8")
        if output.exists() or output.is_symlink():
            raise FileExistsError(output)
        folder.rename(output)
    return dict(
        state="blocked",
        step_sha256=digest,
        stations=sorted(info),
        geometry=audit["state"],
        placement_allowed=False,
        manufacturing_released=False,
    )
