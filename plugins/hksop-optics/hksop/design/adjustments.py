"""Return Creator packages to the same board request, without moving any optical point."""

import math
from copy import deepcopy
from functools import partial

from hksop.design.layout import Underdetermined
from hksop.engine import board
from hksop.engine.pipeline import compile_case
from hksop.engine.point import evaluate
from hksop.language import core
from hksop.library import controls, directory, module, mounts, review


def _intersection(nodes, name, edges):
    """Solve two fixed, nonparallel, central directions, or one complete segment."""
    lines = []
    for edge in edges:
        if name not in (edge["from"], edge["to"]):
            continue
        arriving = edge["to"] == name
        end = edge["from" if arriving else "to"]
        other = nodes.get(end, {})
        if "center_mm" not in other:
            continue
        angle = edge.get(
            "angle_deg", nodes[name].get("in_angle_deg" if arriving else "out_angle_deg")
        )
        if angle is None:
            angle = other.get("out_angle_deg" if arriving else "in_angle_deg")
        if angle is None:
            continue
        ray = board.turn(1 if arriving else -1, 0, board.number(angle))
        source = board.vector(other["center_mm"], 2)
        if "length_mm" in edge:
            return [
                mounts.rounded(p + board.number(edge["length_mm"]) * u)
                for p, u in zip(source, ray, strict=True)
            ]
        lines.append((source, ray))
    if len(lines) != 2:
        return None
    (p, u), (q, v) = lines
    det = u[0] * v[1] - u[1] * v[0]
    if abs(det) < 1e-8:
        return None
    t = ((q[0] - p[0]) * v[1] - (q[1] - p[1]) * v[0]) / det
    return [mounts.rounded(a + t * b) for a, b in zip(p, u, strict=True)]


def _infer(nodes, stations, edges):
    """Use only determinate construction data. The board solver rechecks every constraint."""
    for name, node in nodes.items():
        if "center_mm" in node or "positions_mm" in node:
            continue
        point = _intersection(nodes, name, edges)
        if point is None and name in stations:
            row = stations[name]
            if "anchor_mm" in row and row.get("record", "custom") != "custom":
                try:
                    data = (
                        directory.lookup(row["record"])["entries"].get("kits", {}).get("layout", {})
                    )
                except core.Unknown:
                    continue
                if data.get("placementAllowed") and "opticalCenterMm" in data:
                    pos = data["opticalCenterMm"]
                    delta = board.turn(
                        board.number(pos["xMm"]),
                        board.number(pos["yMm"]),
                        board.number(row.get("yaw_deg", 0)),
                    )
                    point = [
                        mounts.rounded(x + dx)
                        for x, dx in zip(board.vector(row["anchor_mm"], 2), delta, strict=True)
                    ]
        if point is not None:
            node["center_mm"] = point


def _point(nodes, key, height, heights):
    name, _, pin = key.partition(".")
    node = nodes[name]
    if "center_mm" not in node:
        raise core.Unknown("Fix the optical datum at " + key + " before making the mount")
    xy = board.vector(node["center_mm"], 2)
    if pin:
        delta = board.vector(node["ports"][pin].get("offset_mm", [0, 0]), 2)
        xy = [a + b for a, b in zip(xy, delta, strict=True)]
    z = board.number(heights.get(name, height))
    return [*xy, z]


def _wish(src, nodes, name, options, digest, *, automatic=False):
    core.keys(options, "", "axes reserve blocks normal_az_deg live stock_only radius_mm")
    p = src["placement"]
    height = p.get("height_mm", core.loads("62.5"))
    heights = src.get("port_heights_mm", {})
    node = nodes[name]
    if node["kind"] not in mounts.TRANSMISSION | {"mirror"}:
        raise core.Unknown("Need a registered seat and mapping for " + node["kind"])
    row = p["stations"][name]
    core.keys(row, "record", "anchor_mm yaw_deg motorized")
    reference = core.label(row["record"])
    ctr = _point(nodes, name, height, heights)
    if "anchor_mm" in row:
        a, b = board.vector(row["anchor_mm"], 2)
    else:
        grid = p.get("board", {})
        origin = board.vector(grid.get("origin_mm", [core.loads("12.5")] * 2), 2)
        pitch = board.number(grid.get("pitch_mm", core.loads("12.5")))
        core.check(pitch > 0, "Invalid grid pitch")
        phase = float(controls.PITCH) if automatic else 0
        a, b = [
            x + phase + pitch * round((y - x - phase) / pitch)
            for x, y in zip(origin, ctr[:2], strict=True)
        ]
    if reference == "custom":
        core.check(row.get("yaw_deg", 0) == 0, "Use an absolute normal azimuth for a new mount")
        if "normal_az_deg" in options:
            angle = board.number(options["normal_az_deg"])
        elif automatic and node["kind"] == "mirror":
            angle = None
        else:
            raise core.Unknown("A new custom mount requires its zero normal azimuth")
    else:
        info = directory.lookup(reference)["entries"].get("kits", {})
        data = info.get("layout", {})
        if not data.get("placementAllowed"):
            raise core.Unknown("Reference is not permitted for placement: " + reference)
        role = {"qwp": "waveplate", "hwp": "waveplate", "filter": "lens"}.get(
            node["kind"], node["kind"]
        )
        if data.get("opticalType") != role:
            raise core.Unknown("Wrong optical role for the requested seat")
        if "normal_az_deg" in options:
            raise ValueError("Cannot override a catalog normal. Set record=custom for a new datum")
        if node["kind"] in mounts.TRANSMISSION:
            if (
                data.get("opticalType") not in {"lens", "waveplate", "filter", "window"}
                or "opticalSurfaceAngleDeg" not in data
            ):
                raise core.Unknown("Missing transmitting seat normal for " + reference)
            angle = board.number(data["opticalSurfaceAngleDeg"]) + 90
        else:
            if "opticalFrontNormalDeg" not in data:
                raise core.Unknown("No front normal for " + reference)
            angle = board.number(data["opticalFrontNormalDeg"])
        angle += board.number(row.get("yaw_deg", 0))
        slots = info.get("opticalSlots", [])
        if len(slots) != 1 or abs(board.number(slots[0].get("diameterMm", 0)) - 25.4) > 1e-6:
            raise core.Unknown("Need a compatible insert or a new holder for " + reference)
    directions = {}
    radii = [board.number(options.get("radius_mm", 0))]
    core.check(radii[0] >= 0, "Negative beam radius")
    for e in src["edges"]:
        for side, key in (("to", "incident"), ("from", "outgoing")):
            if e[side].partition(".")[0] != name:
                continue
            if key in directions or e[side] != name:
                raise core.Unknown("One central optical visit required for " + name)
            start = _point(nodes, e["from"], height, heights)
            stop = _point(nodes, e["to"], height, heights)
            directions[key] = [
                mounts.rounded(x)
                for x in mounts.unit([j - i for i, j in zip(start, stop, strict=True)])
            ]
            radii.append(board.number(e.get("radius_mm", 0)))
    if len(directions) != 2 or min(radii[1:]) <= 0:
        raise core.Unknown("Need both neighboring points and a positive beam radius at " + name)
    if angle is None:
        # A new review foot may choose a registered coarse clocking. Never
        # rotate a catalog kit or override a caller's mechanical datum.
        x, y, _ = (
            float(b - a)
            for a, b in zip(directions["incident"], directions["outgoing"], strict=True)
        )
        if math.hypot(x, y) < mounts.EPS:
            raise core.Unknown("No horizontal datum for this mirror normal")
        angle = 45 * round(math.degrees(math.atan2(y, x)) / 45)
        options = dict(options, axes=sorted(set(options.get("axes", [])) | {"yaw"}))
    wish = mounts.exact(
        dict(
            format=mounts.WISH,
            station=name,
            project_sha256=digest,
            reference=reference,
            kind=node["kind"],
            anchor_mm=[a, b],
            target_mm=ctr,
            normal_az_deg=mounts.rounded((angle + 180) % 360 - 180),
            radius_mm=max(radii),
            axes=options.get("axes", []),
            reserve=options.get("reserve", {}),
            stock_only=options.get("stock_only", False),
            live=options.get("live", False),
            **directions,
        )
    )
    if "hole_diameter_mm" in p.get("board", {}):
        wish["board_hole_diameter_mm"] = p["board"]["hole_diameter_mm"]
    if "blocks" in options:
        wish["blocks"] = options["blocks"]
    if row.get("motorized", 0):
        wish["live"] = True
    return wish


def _original(wish, placement):
    """Make the physical grid explicit without changing the original project digest."""
    grid = placement.get("board", {})
    return dict(
        wish,
        format=controls.WISH,
        board_pitch_mm=grid.get("pitch_mm", controls.PITCH),
        board_origin_mm=grid.get("origin_mm", [controls.PITCH] * 2),
    )


def _installation(wish, package):
    """Use only canonical mounting offsets. A pending reservation is not stock."""
    anchor = board.vector(wish["anchor_mm"], 2)
    target = board.vector(wish["target_mm"], 3)
    original = wish["format"] == controls.WISH
    layout = (
        dict(size_mm=controls.ENVELOPE, holes_mm=controls.HOLES)
        if original
        else dict(size_mm=mounts.SIZE, holes_mm=mounts.HOLES)
    )
    label = "Pending_" + mounts.fingerprint(wish)[:20]
    info = dict(state="pending", reference=wish["reference"], project_sha256=wish["project_sha256"])
    if package is not None and original:
        core.check(
            package["wish_sha256"] == mounts.fingerprint(wish),
            "Stale or foreign review at " + wish["station"],
        )
        data = package["solution"]
        label = "Review_" + package["wish_sha256"][:20]
        info.update(
            state="review_blocked",
            mapping_sha256=mounts.fingerprint(package),
            controls=data["settings"],
            blocks=data["blocks"],
            step=package["step"],
            model_center_mm=data["center_mm"],
            height_error_mm=data["height_error_mm"],
            placement_allowed=False,
            manufacturing_released=False,
        )
    elif package is not None:
        meta = package["document"]["meta"]
        data = meta["mount"]
        core.check(
            data["wish_sha256"] == mounts.fingerprint(wish),
            "Stale or foreign mount at " + wish["station"],
        )
        layout = meta["layout"]
        label = meta["module"]["id"]
        proof = evaluate(compile_case(package["document"], package["models"]))
        core.check(
            len(proof["comparisons"]) == 3 and all(t["satisfied"] for t in proof["comparisons"]),
            "Mount does not recover the optical direction",
        )
        target = board.vector(data["solution"]["center_mm"], 3)
        info.update(
            state="installed_nominal",
            module=meta["module"],
            step=meta["step"],
            mapping_sha256=mounts.fingerprint(package),
            controls=data["solution"]["settings"],
            blocks=data["solution"]["blocks"],
            normal=data["solution"]["normal"],
            comparisons=proof["comparisons"],
        )
    w, h = map(float, layout["size_mm"])
    optical = dict(xMm=target[0] - anchor[0], yMm=target[1] - anchor[1])
    # The virtual and returned cases occupy the same reserved space and board holes.
    interface = mounts.exact(
        dict(
            opticalType=wish["kind"],
            opticalCenterMm=optical,
            mountingHoleOffsetsMm=[dict(xMm=x, yMm=y) for x, y in layout["holes_mm"]],
            collisionBoundsMm=dict(xMin=-w / 2, xMax=w / 2, yMin=-h / 2, yMax=h / 2),
        )
    )
    primitive = {"lens": "lens_filter", "hwp": "waveplate", "qwp": "waveplate"}.get(
        wish["kind"], wish["kind"]
    )
    return dict(
        id=wish["station"],
        record=label,
        anchor_mm=anchor,
        yaw_deg=0,
        height_mm=target[2],
        actuation="manual",
        primitive=primitive,
        family="adjustable",
        outer_radius_mm=12.7,
        interface=interface,
        mount=info,
    )


def _offset(station, node, placement):
    """Keep a registered built-in optical offset. The anchor need not be the optical centre."""
    if station.get("record") == "custom":
        return True
    try:
        kit = directory.lookup(station["record"])["entries"].get("kits", {})
    except core.Unknown:
        return True
    data = kit.get("layout", {})
    if not data.get("placementAllowed") or "opticalCenterMm" not in data:
        return True
    if kit.get("opticalAxisHeightMm") != placement.get("height_mm", core.loads("62.5")):
        return True
    if "center_mm" not in node:
        return False
    yaw = board.number(station.get("yaw_deg", 0))

    def delta(pos):
        return board.turn(board.number(pos["xMm"]), board.number(pos["yMm"]), yaw)

    anchor = [
        v - d
        for v, d in zip(
            board.vector(node["center_mm"], 2), delta(data["opticalCenterMm"]), strict=True
        )
    ]
    if "anchor_mm" in station:
        return math.dist(anchor, board.vector(station["anchor_mm"], 2)) > 1e-5
    grid = placement.get("board", {})
    origin = board.vector(grid.get("origin_mm", [core.loads("12.5")] * 2), 2)
    pitch = board.number(grid.get("pitch_mm", core.loads("12.5")))
    core.check(pitch > 0, "Invalid grid pitch")
    return any(
        abs(math.remainder(a + d - o, pitch)) > 1e-5
        for hole in data.get("mountingHoleOffsetsMm", [])
        for a, d, o in zip(anchor, delta(hole), origin, strict=True)
    )


def _unchanged(request, node, key, options, plan=None):
    p = request["placement"]
    if any(options.get("reserve", {}).values()) or _offset(p["stations"][key], node, p):
        return False
    heights = request.get("port_heights_mm", {})
    if any(
        key in (e["from"], e["to"]) and (e["from"] in heights or e["to"] in heights)
        for e in request["edges"]
    ):
        return False
    if plan is None:
        return node["kind"] not in mounts.TRANSMISSION | {"mirror"}
    values = plan.get("settings")
    return values is not None and not any(values[a] for a in ("yaw", "pitch"))


def _adjacent(result, details, request):
    """A reverse LX7 cannot assume an occupied or off-board adjacent post."""
    spec = result["placement"]
    rows = spec["stations"]
    grid = spec["board"]
    reserved = request.get("placement", {}).get("occupied_holes_mm", [])
    for name, row in details.items():
        trans = row.get("configuration", {}).get("translation", {})
        other = trans.get("adjacent_site_mm")
        if other is None:
            continue
        busy = [*reserved, *(p for k, r in rows.items() if k != name for p in r["holes_mm"])]
        holes = [[a + b for a, b in zip(other, delta, strict=True)] for delta in controls.HOLES]
        available = all(
            all(
                origin <= v <= span - origin
                for v, origin, span in zip(h, grid["origin_mm"], grid["size_mm"], strict=True)
            )
            and not any(math.dist(h, p) < 1e-6 for p in busy)
            for h in holes
        )
        row["adjacent_holes_available"] = available
        if not available:
            result["state"] = "fail"
            result.setdefault("issues", []).append(
                name + ": reversed LX7 requires the adjacent post holes"
            )


def run(request, layout, *, replay=False, required=None):
    if required is None and not any(
        k in request for k in ("adjustments", "port_heights_mm", "modules")
    ):
        return layout(request, prepare=board.prepare)
    args = deepcopy(request)
    candidates = args.pop("modules", [])
    digest = mounts.fingerprint(args)
    explicit = args.pop("adjustments", {})
    heights = args.pop("port_heights_mm", {})
    core.check(
        isinstance(candidates, list) and isinstance(explicit, dict) and isinstance(heights, dict),
        "Bad mount request",
    )
    if required is not None:
        explicit.setdefault("*", {})
    if not explicit:
        core.check(not candidates and not heights, "Select the adjustable stations first")
        return layout(args, prepare=board.prepare)
    nodes = {v["id"]: v for v in args["nodes"]}
    core.check(len(nodes) == len(args["nodes"]), "Repeated node")
    stations = args.setdefault("placement", {}).setdefault("stations", {})
    core.check(
        isinstance(stations, dict) and all(isinstance(item, dict) for item in explicit.values()),
        "Expected station requirements",
    )
    detect = explicit.pop("*", None)
    automatic = set()
    retained = set()
    if detect is not None:
        core.keys(detect, "", "stock_only reserve radius_mm")
        # Keep an unbound part visible. Never assume an arbitrary kit or normal.
        automatic = {n for n in nodes if n not in explicit and nodes[n]["kind"] != "port"}
        if required is not None:
            retained = automatic - required
            automatic -= retained
        for key, option in explicit.items():
            merged = {**detect, **option}
            if "reserve" in detect:
                merged["reserve"] = {**detect["reserve"], **option.get("reserve", {})}
            explicit[key] = merged
        explicit.update({n: detect for n in sorted(automatic)})
    for name in explicit:
        stations.setdefault(name, {}).setdefault("record", "custom")
    _infer(nodes, stations, args["edges"])
    core.check(
        explicit.keys() <= nodes.keys() and explicit.keys() <= stations.keys(),
        "Undefined mount station",
    )
    core.check(
        heights.keys() <= nodes.keys() and all(nodes[n]["kind"] == "port" for n in heights),
        "Only boundary ports may have a different height",
    )
    for k, v in heights.items():
        core.check(
            board.number(v) > 0
            and any(
                (e["from"] == k and e["to"] in explicit) or (e["to"] == k and e["from"] in explicit)
                for e in args["edges"]
            ),
            "Height must belong to a connected boundary port",
        )
    # Override a ray radius only in the conservative direction, for both the
    # physical CAD check and the planar route. Never shrink the source envelope.
    for e in args["edges"]:
        for side in ("from", "to"):
            options = explicit.get(e[side].partition(".")[0], {})
            if "radius_mm" in options:
                core.check(
                    board.number(options["radius_mm"]) > 0
                    and board.number(e.get("radius_mm", 0)) >= 0,
                    "Positive mount radius required",
                )
                e["radius_mm"] = max(e.get("radius_mm", 0), options["radius_mm"])
    inferred = dict(args, port_heights_mm=heights)
    packages = {}
    for req in candidates:
        if req.get("format") == controls.REVIEW:
            key = review.validate(req)["wish"]["station"]
        else:
            meta = module.validate(req)["document"]["meta"]
            core.check(mounts.is_mount(meta), "Expected a Creator mount package")
            key = meta["mount"]["wish"]["station"]
            replay = True
        core.check(key in explicit and key not in packages, "Unexpected or duplicate mount " + key)
        packages[key] = req
    core.check(
        not replay or all(d.get("format") != controls.REVIEW for d in packages.values()),
        "Do not mix original reviews and archived nominal modules",
    )
    pending = {}
    details = {}
    bound = {}
    unchanged = retained
    for name, options in sorted(explicit.items()):
        core.check(nodes[name]["kind"] != "port", "Cannot install at a reference port")
        try:
            wish = _wish(
                inferred,
                nodes,
                name,
                options,
                digest,
                automatic=required is not None and not replay,
            )
            if not replay:
                wish = _original(wish, inferred["placement"])
            plan = mounts.legacy_solve(wish) if replay else controls.solve(wish)
            if (
                required is None
                and name in automatic
                and _unchanged(inferred, nodes[name], name, options, plan)
            ):
                core.check(name not in packages, "Unneeded custom mount at " + name)
                unchanged.add(name)
                continue
            if name not in packages or not replay:
                pending[name] = wish
            if replay or "configuration" in plan:
                bound[name] = _installation(wish, packages.get(name))
            else:
                core.check(name not in packages, "Stale or incompatible review at " + name)
            details[name] = dict(plan, station=name, installed=replay and name in packages)
            if not replay:
                details[name]["review_returned"] = name in packages
        except core.Unknown as exc:
            core.check(name not in packages, "Missing datum for returned station " + name)
            if (
                required is None
                and name in automatic
                and _unchanged(inferred, nodes[name], name, options)
            ):
                unchanged.add(name)
                continue
            related = [
                e
                for e in args["edges"]
                if any(e[side].partition(".")[0] == name for side in ("from", "to"))
            ]
            neighbors = {e[side].partition(".")[0] for e in related for side in ("from", "to")} - {
                name
            }
            pending[name] = dict(
                format=mounts.WISH if replay else controls.WISH,
                station=name,
                project_sha256=digest,
                reference=stations[name].get("record"),
                kind=nodes[name]["kind"],
                instance=deepcopy(stations[name]),
                node=deepcopy(nodes[name]),
                options=options,
                missing=str(exc),
                rays=related,
                neighbors=[nodes[k] for k in sorted(neighbors)],
                board=args["placement"].get("board", {}),
                height_mm=args["placement"].get("height_mm", core.loads("62.5")),
                port_heights_mm={k: heights[k] for k in sorted(neighbors) if k in heights},
            )
            details[name] = dict(state="unknown", reason=str(exc), installed=False)
    unresolved = [k for k in explicit if k not in bound and k not in unchanged]
    if unresolved:
        # Keep the available work orders even when a different payload lacks its datum.
        for key in unresolved:
            del args["placement"]["stations"][key]
            nodes[key].setdefault("size_mm", mounts.SIZE.copy())
    try:
        result = layout(args, prepare=partial(board.prepare, adjustable=bound))
    except (core.Unknown, Underdetermined) as exc:
        result = dict(state="unknown", issues=[str(exc)], manufacturing_released=False)
    if pending and result.get("state") == "pass":
        result["state"] = "unknown"
    for key in unresolved:
        result.setdefault("issues", []).append(key + ": " + details[key]["reason"])
    result.update(
        wishes=pending,
        mounts=details,
        source_sha256=digest,
        kept_standard=sorted(unchanged),
        adjustment_scope="Fixed central visits, three-dimensional reflection, projected board clearance. STEP and loaded motion are separate checks.",
    )
    if result.get("placement"):
        for key in details.keys() & result["placement"]["stations"].keys():
            if "settings" in details[key]:
                result["placement"]["stations"][key]["mount"]["controls"] = details[key]["settings"]
        result["placement"]["scope"] += (
            " Archived nominal modules." if replay else " Review sites are reserved, not installed."
        )
        if not replay:
            _adjacent(result, details, request)
    return result
