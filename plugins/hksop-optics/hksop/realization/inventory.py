"""World-space physical inventory, shared by whole machines and single-board plans.

A beam endpoint is either a declared reference port or a physical station.
Unspecified anchors are proposals, never evidence for an installed support.
"""

import math
from collections import defaultdict
from copy import deepcopy

from hksop import handoff
from hksop.engine import board
from hksop.language import core
from hksop.library import controls, directory, mounts, records
from hksop.realization import geometry, scene
from hksop.storage import library

EPS = 1e-5
require = scene.require
number = board.number
vector = board.vector


def _xyz(x):
    return vector(x, 3)


def _rot(v, yaw):
    return [*board.turn(*v[:2], yaw), *v[2:]]


def _diff(p, q):
    return [a - b for a, b in zip(p, q, strict=True)]


def _move(p, q):
    return [a + b for a, b in zip(p, q, strict=True)]


def _round(v):
    return [mounts.rounded(x, 10) for x in v]


def _pose(position, yaw):
    matrix = scene.transform(*position[:2], yaw)
    matrix[2][3] = position[2]
    return [_round(v) for v in matrix]


def _boards(rows):
    result = {}
    for key, record in rows.items():
        spec = deepcopy(record)
        origin = _xyz(spec.pop("world_mm", [0, 0, 0]))
        yaw = number(spec.pop("yaw_deg", 0))
        blocked = spec.pop("occupied_holes_mm", [])
        grid = scene.board_spec(spec)
        result[core.label(key)] = dict(
            world_mm=origin,
            yaw_deg=yaw,
            grid=grid,
            spec=spec,
            occupied_holes_mm=blocked,
            matrix=_pose(origin, yaw),
        )
    return result


def _beams(src, stations):
    ports = src.get("ports", {})
    core.check(not ports.keys() & stations.keys(), "A physical station cannot be a reference port")
    rays = defaultdict(lambda: dict(incident=[], outgoing=[]))
    beams = []
    for i, edge in enumerate(src["beams"]):
        core.keys(edge, "from to", "id radius_mm start_mm end_mm")
        ends = []
        for k, field in (("from", "start_mm"), ("to", "end_mm")):
            key = core.label(edge[k])
            if key not in stations and key not in ports:
                stations[key] = dict(kind="unknown", reason="Undeclared beam endpoint")
            point = edge.get(field, ports.get(key, stations.get(key, {}).get("center_mm")))
            if point is not None:
                if key in ports:
                    core.check(
                        math.dist(_xyz(point), _xyz(ports[key])) < EPS,
                        "Reference point changed at " + key,
                    )
                elif key in stations:
                    stations[key].setdefault("center_mm", point)
            ends.append(_xyz(point) if point is not None else None)
        radius = edge.get("radius_mm", src.get("beam_radius_mm", 0))
        core.check(number(radius) >= 0, "Negative beam radius")
        row = dict(
            id=core.label(edge.get("id", "beam_" + str(i + 1))),
            start_mm=ends[0],
            end_mm=ends[1],
            radius_mm=radius,
        )
        axis = None
        if all(ends):
            d = _diff(ends[1], ends[0])
            if math.hypot(*d) > EPS:
                axis = mounts.unit(d)
        for k, name, point in (("from", "outgoing", ends[0]), ("to", "incident", ends[1])):
            row[k] = edge[k]
            if edge[k] in stations:
                rays[edge[k]][name].append(
                    dict(id=row["id"], point=point, axis=axis, radius_mm=radius)
                )
        row["resolved"] = axis is not None and radius > 0
        beams.append(row)
    core.check(len({b["id"] for b in beams}) == len(beams), "Duplicate beam ID")
    return beams, rays


def _normal(rays):
    """Repeated or reciprocal paths are one seat only for a common reflecting plane."""
    incoming, outgoing = (rays[k] for k in ("incident", "outgoing"))
    require(incoming and outgoing, "Need incident and outgoing rays")
    require(
        all(v["axis"] is not None and v["radius_mm"] > 0 for v in incoming + outgoing),
        "Missing radius or endpoint for this reflection",
    )
    solutions = []
    for second in outgoing:
        first = incoming[0]
        delta = _diff(second["axis"], first["axis"])
        if math.hypot(*delta) < mounts.EPS:
            continue
        normal = mounts.unit(delta)

        def match(a, choices):
            v = mounts.reflect(a["axis"], normal)
            return any(
                math.dist(v, b["axis"]) < mounts.EPS and math.dist(a["point"], b["point"]) < EPS
                for b in choices
            )

        if all(
            match(a, outgoing) and mounts.dot(a["axis"], normal) < -mounts.EPS for a in incoming
        ) and all(match(b, incoming) for b in outgoing):
            if not any(math.dist(normal, n) < mounts.EPS for n, _ in solutions):
                solutions.append((normal, second))
    require(len(solutions) == 1, "Need one consistent front normal for every reflection")
    n, out = solutions[0]
    return n, incoming[0]["axis"], out["axis"]


def _frame(s, boards):
    key = s.get("board")
    if key is not None:
        require(key in boards, "Missing board frame")
        frame = boards[key]
        origin, yaw = frame["world_mm"], frame["yaw_deg"]
        anchor = vector(s["anchor_mm"], 2) if "anchor_mm" in s else None
    else:
        frame, yaw, anchor = None, 0, None
        if "anchor_mm" in s:
            a = _xyz(s["anchor_mm"])
            origin, anchor = [0, 0, a[2]], a[:2]
        else:
            # Free-space design study. The unknown support below this reference
            # plane is explicitly recorded. Existing boards are never moved.
            require("center_mm" in s, "Missing optical target and support datum")
            x, y, z = _xyz(s["center_mm"])
            origin, anchor = [x, y, z - 62.5], [0, 0]
    center = _rot(_diff(_xyz(s["center_mm"]), origin), -yaw) if "center_mm" in s else None
    return frame, origin, yaw, anchor, center


def _kit(key, s, rays, boards, source):
    """Return an unchanged registered pose only if every declared requirement fits."""
    ref = s.get("record")
    require(ref and ref != "custom", "No bound standard kit")
    data = directory.lookup(core.label(ref))["entries"].get("kits", {})
    layout = data.get("layout", {})
    require(
        layout.get("placementAllowed")
        and layout.get("opticalCenterMm")
        and data.get("opticalAxisHeightMm") is not None,
        "Unsupported catalog datum",
    )
    kind = s["kind"]
    role = {
        "coupler": "fiber_port",
        "source": "fiber_port",
        "dump": "terminal",
        "detector": "terminal",
        "aom": "modulator",
        "dichroic": "mirror",
        "lens": "lens_filter",
        "filter": "lens_filter",
        "hwp": "waveplate",
        "qwp": "waveplate",
        "dual": "waveplate",
        "pbs": "beamsplitter",
        "sampler": "beamsplitter",
    }.get(kind, kind)
    require(data.get("primitive") == role, "Different registered optical role")
    if kind in ("dichroic", "mirror"):
        require(layout.get("opticalType") == kind, "Different reflecting interface")
    # A missing family is not evidence that a PBS can sample power without
    # polarization dependence. A photodiode and a dump are different terminals.
    family = (data.get("family") or data.get("category") or "").replace("-", "_")
    if kind in ("pbs", "sampler"):
        require(family == ("pbs" if kind == "pbs" else "npbs"), "Wrong splitter")
    if kind in ("aom", "detector", "dump"):
        expected = "beam_dump" if kind == "dump" else kind
        require(family == expected, "Wrong terminal or modulator")
    if "motorized" in s:
        require(
            data.get("actuation") in ("motorized", "manual", "fixed")
            and (data["actuation"] == "motorized") == bool(s["motorized"]),
            "Actuation mismatch",
        )
    slots = data.get("opticalSlots", [])
    if "diameter_mm" in s:
        require(
            any(
                abs(number(v.get("diameterMm", 0)) - number(s["diameter_mm"])) < EPS for v in slots
            ),
            "Wrong insert diameter",
        )
    if kind == "dual":
        require(len([v for v in slots if v.get("type") == "waveplate"]) >= 2, "Two slots needed")
    frame, origin, yaw, anchor, center = _frame(s, boards)
    angle = number(s.get("yaw_deg", 0))
    datum = layout["opticalCenterMm"]
    delta = board.turn(number(datum["xMm"]), number(datum["yMm"]), angle)
    height = number(data["opticalAxisHeightMm"])
    if frame is None and "anchor_mm" not in s:
        origin = [0, 0, _xyz(s["center_mm"])[2] - height]
        center = _diff(_xyz(s["center_mm"]), origin)
        anchor = None
    if anchor is None:
        require(center is not None, "Need an optical target or an anchor")
        anchor = _diff(center[:2], delta)
    hit = [*_move(anchor, delta), height]
    require(center is None or math.dist(hit, center) < EPS, "Kit misses optical target")
    at = _move(origin, _rot(hit, yaw))
    station = dict(id=key, interface=layout, anchor_mm=anchor, yaw_deg=angle)
    if frame is not None:
        board._mount(station, frame["grid"], set())
    diameters = [number(v["diameterMm"]) for v in slots if "diameterMm" in v]
    visits = rays["incident"] + rays["outgoing"]
    routes = []
    for side, sign in (("incident", 1), ("outgoing", -1)):
        for line in rays[side]:
            v, point = line["axis"], line["point"]
            require(v is not None and line["radius_mm"] > 0, "Missing beam radius or endpoint")
            require(
                abs(v[2]) < mounts.EPS and abs(point[2] - at[2]) < EPS,
                "Out-of-plane visit needs a registered 3D pose",
            )
            p = _rot(_diff(point, origin), -yaw)[:2]
            routes.append(
                dict(
                    angle_deg=math.degrees(math.atan2(v[1], v[0])) - yaw,
                    points_mm=[p, p],
                    radius_mm=float(line["radius_mm"]),
                    **{"from": key if sign < 0 else "", "to": key if sign > 0 else ""},
                )
            )
    if visits:
        if kind == "mirror":
            require("opticalFrontNormalDeg" in layout, "No registered front normal")
            _normal(rays)
        board._check_ports(
            dict(
                station,
                center_mm=hit[:2],
                outer_radius_mm=min(diameters) / 2 if diameters else None,
            ),
            routes,
        )
    position = _move(origin, _rot([*anchor, 0], yaw))
    row = dict(
        record=ref,
        center_mm=_round(at),
        matrix=_pose(position, yaw + angle),
        holes_mm=station.get("holes_mm", []),
        board=s.get("board"),
        state="stock_pose",
        support_verified=False,
    )
    root, index, blocked, cache = source
    require(root and ref in index, "Attach the original Library record")
    item = index[ref]
    require(
        not blocked[ref]
        and item["type"] == "kit"
        and item["geometry"].get("placementAllowed")
        and item["status"] == "review",
        "Kit blocked or unavailable",
    )
    assets = [a for a in item["assets"] if a["role"] == "step"]
    require(len(assets) == 1, "Expected a unique original assembly STEP")
    asset = assets[0]
    if asset["sha256"] not in cache:
        geometry.asset_path(root, asset)
        cache.add(asset["sha256"])
    row.update(
        asset=asset,
        revision=item["revision"],
        optical_datum_verified=item["interfaces"].get("opticalDatumVerified") is True,
    )
    return row


def _select(key, s, rays, boards, source, trials):
    """Try the specified seat or caller-approved substitutes, then eligible stock.

    Do not silently swap a specified payload. For an unbound planar mirror
    the requested diameter and all visits constrain the stock search.
    """
    record = s.get("record")
    allowed = s.get("candidates", [])
    choices = ([record] if record else []) + allowed
    if (
        not choices
        and s["kind"] == "mirror"
        and not s.get("reason")
        and not s.get("adjustments")
        and "diameter_mm" in s
    ):
        # Only try catalog kits with a verified attached optical datum.
        choices = sorted(
            k
            for k, v in source[1].items()
            if v.get("kind") == "mirror"
            and v.get("type") == "kit"
            and v.get("interfaces", {}).get("opticalDatumVerified")
        )
    if not choices:
        raise core.Unknown("No bound standard kit")
    held = None
    for ref in dict.fromkeys(choices):
        clocks = [s.get("yaw_deg", 0)] if ref == record or "yaw_deg" in s else [0, 90, 180, 270]
        for clock in clocks:
            attempt = dict(record=ref, yaw_deg=clock)
            trials.append(attempt)
            try:
                row = _kit(key, dict(s, **attempt), rays, boards, source)
            except (core.Unknown, ValueError, OSError, KeyError) as exc:
                attempt["reason"] = str(exc) or "Incompatible pose"
                continue
            if row["optical_datum_verified"]:
                attempt["matched"] = True
                return row
            attempt["reason"] = "Original geometry available. Verify the optical datum"
            if held is None and ref == record:
                held = row
    if held is not None:
        return held
    raise core.Unknown(trials[0]["reason"])


def _correction(s, rays, boards):
    """Corrections relative to the declared stock pose, before changing carriers."""
    if not s.get("record") or s["record"] == "custom":
        return {}
    try:
        data = directory.lookup(s["record"])["entries"]["kits"]
        layout = data["layout"]
        frame, _, yaw, anchor, center = _frame(s, boards)
        angle = number(s.get("yaw_deg", 0))
        result = {}
        if anchor is not None and center and (frame or "anchor_mm" in s):
            c = layout["opticalCenterMm"]
            delta = board.turn(number(c["xMm"]), number(c["yMm"]), angle)
            nominal = [*_move(anchor, delta), number(data["opticalAxisHeightMm"])]
            result["shift_mm"] = _round(_diff(center, nominal))
        if s["kind"] == "mirror" and "opticalFrontNormalDeg" in layout:
            nominal = (angle + number(layout["opticalFrontNormalDeg"]) + 180) % 360 - 180
            result["normal_az_deg"] = mounts.rounded(nominal)
            try:
                normal, _, _ = _normal(rays)
            except core.Unknown:
                return result
            x, y, z = _rot(normal, -yaw)
            result["yaw_deg"] = mounts.rounded(
                (math.degrees(math.atan2(y, x)) - nominal + 180) % 360 - 180, 8
            )
            result["pitch_deg"] = mounts.rounded(math.degrees(math.atan2(z, math.hypot(x, y))), 8)
        return result
    except (core.Unknown, ValueError, KeyError):
        return {}


def _candidate(project, key, s, rays, boards):
    require(s["kind"] == "mirror", "Need a registered payload, seat and transfer for " + s["kind"])
    reference = s.get("record") or "custom"
    diameter = s.get("diameter_mm")
    if diameter is None and reference != "custom":
        try:
            kit = directory.lookup(reference)["entries"].get("kits", {})
        except core.Unknown:
            kit = {}
        slots = kit.get("opticalSlots", [])
        if len(slots) == 1 and slots[0].get("type") == "mirror":
            diameter = slots[0].get("diameterMm")
    require(diameter is None or abs(number(diameter) - 25.4) < EPS, "S5 needs a 25.4 mm insert")
    frame, origin, yaw, anchor, center = _frame(s, boards)
    require(center and center[2] > 0, "Missing target above the support")
    normal, incoming, outgoing = _normal(rays)
    visits = rays["incident"] + rays["outgoing"]
    x, y, _ = _rot(normal, -yaw)
    require(math.hypot(x, y) > mounts.EPS, "Vertical normal requires a different support")
    extra = s.get("adjustments", {})
    core.keys(extra, "", "normal_az_deg axes live stock_only reserve blocks radius_mm")
    previous = _correction(s, rays, boards)
    require(
        "normal_az_deg" not in extra or "normal_az_deg" not in previous,
        "Use a custom reference to change the original mechanical datum",
    )
    angle = previous.get(
        "normal_az_deg", extra.get("normal_az_deg", 45 * round(math.degrees(math.atan2(y, x)) / 45))
    )
    options = {k: extra[k] for k in ("blocks",) if k in extra}
    radius = max(number(extra.get("radius_mm", 0)), *(float(v["radius_mm"]) for v in visits))
    for v in visits:
        require(
            math.dist(v["point"], _xyz(s["center_mm"])) < EPS,
            "Decentered visits need a separate insert and aperture design",
        )
        require(
            radius / abs(mounts.dot(normal, v["axis"])) <= 12.7 + EPS,
            "Projected ray envelope exceeds the original mirror",
        )
    if frame:
        grid = frame["spec"]
        options.update(
            board_hole_diameter_mm=grid["hole_diameter_mm"],
            board_pitch_mm=grid["pitch_mm"],
            board_origin_mm=grid["origin_mm"],
        )
        if anchor is None:
            p = number(grid["pitch_mm"])
            offsets = [number(a) + float(controls.PITCH) for a in grid["origin_mm"]]
            anchor = [o + p * round((v - o) / p) for o, v in zip(offsets, center[:2], strict=True)]
    wish = mounts.exact(
        dict(
            format=controls.WISH,
            project_sha256=project,
            station=key,
            reference=reference,
            kind="mirror",
            anchor_mm=_round(anchor),
            target_mm=_round(center),
            normal_az_deg=angle,
            incident=_round(_rot(incoming, -yaw)),
            outgoing=_round(_rot(outgoing, -yaw)),
            radius_mm=mounts.rounded(radius),
            axes=extra.get("axes", ["yaw"]),
            reserve=extra.get("reserve", {}),
            stock_only=extra.get("stock_only", False),
            live=bool(s.get("motorized")) or extra.get("live", False),
            **options,
        )
    )
    controls.solve(wish)
    return wish


def _return(s, boards, doc):
    """Transfer the actual review foot. Preserve residuals in the world frame."""
    frame, origin, yaw, _, _ = _frame(s, boards)
    wish, solution = doc["wish"], doc["solution"]
    pos = _move(origin, _rot([*vector(wish["anchor_mm"], 2), 0], yaw))
    center = _move(origin, _rot(_xyz(solution["center_mm"]), yaw))
    target = _xyz(s["center_mm"])
    holes = [_move(vector(wish["anchor_mm"], 2), vector(v, 2)) for v in solution["holes_mm"]]
    adjacent = solution["configuration"].get("translation", {}).get("adjacent_site_mm")
    reserve = (
        []
        if adjacent is None
        else [_move(vector(adjacent, 2), vector(v, 2)) for v in controls.HOLES]
    )
    return dict(
        state="review_blocked",
        reserve_holes_mm=reserve,
        board=s.get("board"),
        matrix=_pose(pos, yaw),
        center_mm=_round(center),
        target_mm=_round(target),
        residual_mm=_round(_diff(center, target)),
        holes_mm=holes,
        normal=_round(_rot(_xyz(solution["normal"]), yaw)),
        support_datum="board" if frame else ("anchor" if "anchor_mm" in s else "provisional"),
        installed=False,
        placement_allowed=False,
        manufacturing_released=False,
    )


def _conflicts(rows, boards):
    """Count shared, off-board and reserved holes across every stock and returned foot."""

    def token(pt):
        return tuple(round(float(v), 5) for v in pt)

    failures = {}
    used = {(k, token(p)): None for k, b in boards.items() for p in b["occupied_holes_mm"]}
    for key, row in rows.items():
        name = row.get("board")
        if name not in boards:
            continue
        grid = boards[name]["grid"]
        for point in (*row.get("holes_mm", []), *row.get("reserve_holes_mm", [])):
            for v, o, d in zip(point, grid["origin_mm"], grid["size_mm"][:2], strict=True):
                if (
                    not o - EPS <= v <= d - o + EPS
                    or abs(math.remainder(v - o, grid["pitch_mm"])) > EPS
                ):
                    failures[key] = "Foot misses a board hole"
            tag = name, token(point)
            if tag in used and used[tag] != key:
                reason = "Shared or reserved mounting hole"
                failures[key] = reason
                if used[tag] is not None:
                    failures[used[tag]] = reason
            used[tag] = key
    return failures


def _library():
    root = library.attached()
    if root is not None:
        try:
            rev, index, _ = library.read(root)
            return rev, (root, index, records.blockers(index), set())
        except (core.Unknown, OSError, ValueError, KeyError):
            pass
    return None, (None, {}, {}, set())


def assemble(request, *, frozen=None, project=None, gaps=None):
    """Reconcile an entire physical design, including unsupported payloads."""
    project = project or mounts.fingerprint(request)
    boards = _boards(request.get("boards", {}))
    stations = deepcopy(request["stations"])
    beams, rays = _beams(request, stations)
    core.check(stations, "An assembly needs a physical inventory")
    revision, source = (
        _library()
        if any(
            s.get("candidates")
            or s.get("record") not in (None, "custom")
            or (s.get("kind") == "mirror" and not s.get("reason") and s.get("center_mm"))
            for s in stations.values()
        )
        else (None, (None, {}, {}, set()))
    )
    rows, wishes, trials = {}, {}, {}
    failures = dict(gaps or {})
    for key, s in stations.items():
        core.label(key)
        core.keys(
            s,
            "kind",
            "record center_mm board anchor_mm yaw_deg diameter_mm motorized adjustments reason intent candidates",
        )
        core.label(s["kind"])
        allowed = s.get("candidates", [])
        core.check(
            isinstance(allowed, list) and all(isinstance(k, str) and k.strip() for k in allowed),
            "Expected a list of candidate kit IDs",
        )
        if "record" in s:
            core.label(s["record"])
        if "motorized" in s:
            core.check(
                type(s["motorized"]) is int and s["motorized"] in (0, 1), "Use motorized=0 or 1"
            )
        if s.get("reason"):
            failures[key] = core.label(s["reason"])
        try:
            row = _select(key, s, rays[key], boards, source, trials.setdefault(key, []))
            rows[key] = row
            if not row["optical_datum_verified"]:
                failures.setdefault(key, "Original geometry available. Verify the optical datum")
            if s.get("adjustments"):
                failures.setdefault(key, "Check the requested adjustment")
        except (OSError, core.Unknown, ValueError, KeyError) as exc:
            failures.setdefault(key, str(exc))
    failures.update(_conflicts(rows, boards))
    for key, reason in sorted(failures.items()):
        s = stations[key]
        try:
            if key in rows and not rows[key]["optical_datum_verified"] and not s.get("adjustments"):
                raise core.Unknown(reason)
            wishes[key] = _candidate(project, key, s, rays[key], boards)
        except (core.Unknown, ValueError, KeyError) as exc:
            wishes[key] = handoff.missing(
                project,
                key,
                s["kind"],
                str(exc),
                station_spec=s,
                stock_gap=reason,
                rays=dict(rays[key]),
                board=boards.get(s.get("board")),
            )
        if key in rows:
            rows[key]["state"] = "stock_under_review"
        else:
            rows[key] = dict(state="needs_design", target_mm=s.get("center_mm"))
    exchange = handoff.dispatch(project, wishes, frozen=frozen)
    jobs, reports, _ = exchange
    for key, doc in reports.items():
        rows[key] = dict(
            _return(stations[key], boards, doc),
            model=jobs[key]["model"],
            report=jobs[key]["report"],
            controls=jobs[key]["controls"],
        )
    for key in failures:
        if previous := _correction(stations[key], rays[key], boards):
            rows[key]["from_stock"] = previous
    conflicts = _conflicts(rows, boards)
    checks = dict(
        support_unverified=sorted(k for k, s in stations.items() if not s.get("board")),
        missing_visits=sorted(k for k in stations if not any(rays[k].values())),
        incomplete_beams=[b["id"] for b in beams if not b["resolved"]],
        mounting_conflicts=conflicts,
    )
    core.check(rows.keys() == stations.keys(), "Incomplete assembly")
    result = dict(
        format="HKSOP-AssemblyReview/1",
        source_sha256=project,
        state="unknown",
        library_revision=revision,
        manufacturing_released=False,
        components=rows,
        boards=boards,
        beams=beams,
        wishes=wishes,
        stock_gaps=failures,
        stock_trials=trials,
        checks=checks,
        scope="World-space model review. Unknown supports, alignment, optical performance and clearances are not certified.",
    )
    return handoff.attach(mounts.exact(result), project, stations.keys() - wishes.keys(), exchange)
