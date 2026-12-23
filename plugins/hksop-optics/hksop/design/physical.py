"""Inventory physical gaps independently of the first failed route or kit."""

import math
from copy import deepcopy

from hksop import handoff
from hksop.design import adjustments, layout, modules
from hksop.engine import board
from hksop.language import core
from hksop.library import controls, mounts


def _legs(nodes, edges, key, default):
    """Recreate only determinate visits in order to check a stock pose."""
    legs = []
    for e in edges:
        if all(e[s].partition(".")[0] != key for s in ("from", "to")):
            continue
        try:
            p, q = [adjustments._point(nodes, e[s], 1, {})[:2] for s in ("from", "to")]
        except core.Unknown:
            continue
        angle = math.degrees(math.atan2(q[1] - p[1], q[0] - p[0]))
        legs.append(
            dict(
                e,
                points_mm=[p, q],
                angle_deg=angle,
                radius_mm=max(board.number(e.get("radius_mm", 0)), default),
            )
        )
    return legs


def _screen(src, base):
    """Evaluate all station contracts, including those after a placement error."""
    spec = src.get("placement", {})
    stations = spec.get("stations", {})
    table, _, _ = layout._nodes(src["nodes"], bound=True)
    nodes = {v["id"]: deepcopy(v) for v in src["nodes"]}
    adjustments._infer(nodes, stations, src["edges"])
    defaults = src.get("adjustments", {}).get("*", {})
    radius = board.number(defaults.get("radius_mm", 0))
    dims = board.vector(src["board_mm"], 2)
    failures, used = {}, {}
    heights = src.get("port_heights_mm", {})
    for key, node in nodes.items():
        if node["kind"] == "port":
            continue
        if key not in stations or stations[key].get("record", "custom") == "custom":
            failures[key] = "No registered station binding"
            continue
        if any(defaults.get("reserve", {}).values()) or any(
            (e["from"] == key and e["to"] in heights) or (e["to"] == key and e["from"] in heights)
            for e in src["edges"]
        ):
            failures[key] = "A stock planar pose does not prove the requested motion or 3D ray"
            continue
        try:
            check, anchors, _ = board.prepare(
                dict(spec, stations={key: stations[key]}), {key: table[key]}, dims
            )
            point = node.get("center_mm")
            if point is not None:
                anchors[key] = board.vector(point, 2)
            if key not in anchors:
                chosen = base.get("placement", {}).get("stations", {}).get(key)
                if chosen:
                    anchors[key] = chosen["center_mm"]
                elif base.get("state") != "pass":
                    raise core.Unknown("Unresolved station datum")
            row = check(anchors, _legs(nodes, src["edges"], key, radius))
            if key in row["missing"]:
                raise core.Unknown(row["missing"][key])
            for point in row["stations"].get(key, {}).get("holes_mm", []):
                hole = tuple(round(x, 5) for x in point)
                if hole in used:
                    failures[key] = failures[used[hole]] = "Shared mounting hole"
                used[hole] = key
        except (core.Unknown, ValueError) as exc:
            failures[key] = str(exc)
    return failures


def _stock(request):
    spec = {
        k: v for k, v in request.items() if k not in ("port_heights_mm", "adjustments", "modules")
    }
    try:
        return layout.layout(spec, prepare=board.prepare)
    except (core.Unknown, layout.Underdetermined) as exc:
        return dict(state="unknown", issues=[str(exc)], manufacturing_released=False)


def place(request, *, frozen=None):
    """Retain successful stock. Issue all other stations and check the returned poses."""
    if not any(
        k in request for k in ("placement", "adjustments", "port_heights_mm", "modules")
    ) and all(row.get("kind") == "port" or "size_mm" in row for row in request["nodes"]):
        # This is a rectangular route sketch, with no assertion about physical stock.
        result = _stock(request)
        return _sketch(request, result, result, frozen=frozen)
    if any(m.get("format") != controls.REVIEW for m in request.get("modules", [])):
        # Validate the legacy binding, then re-solve every station with the original
        # controls. A nominal return is never evidence of physical fulfilment.
        adjustments.run(request, layout.layout)
        current = place({k: v for k, v in request.items() if k != "modules"}, frozen=frozen)
        current["archived_nominal_replaced"] = True
        return current
    keys = {r["id"] for r in request["nodes"] if r["kind"] != "port"}
    base = {}
    if "stations" in request.get("placement", {}) and not request.get("adjustments"):
        if all("record" in s for s in request["placement"].get("stations", {}).values()):
            base = _stock(request)
    if (
        base.get("state") == "pass"
        and not request.get("port_heights_mm")
        and not request.get("modules")
    ):
        return handoff.attach(base, mounts.fingerprint(request), keys, ({}, {}, {}))
    failures = _screen(request, base)
    required = set(failures)
    if base and not required and not request.get("modules") and not request.get("port_heights_mm"):
        return handoff.attach(base, mounts.fingerprint(request), keys, ({}, {}, {}))
    result = adjustments.run(request, layout.layout, required=required)
    project = result["source_sha256"]
    exchange = handoff.dispatch(project, result["wishes"], frozen=frozen)
    _, reports, _ = exchange
    if reports:
        docs = {m["wish"]["station"]: m for m in request.get("modules", [])}
        docs.update(reports)
        result = adjustments.run(
            dict(request, modules=list(docs.values())), layout.layout, required=required
        )
    if base.get("state") == "fail":
        result["state"] = "fail"
        result["issues"] = list(dict.fromkeys([*base["issues"], *result.get("issues", [])]))
    if base.get("placement") and not reports:
        # Preserve failing stock evidence, e.g. an unverified drive still
        # occupies its original four holes until a real replacement exists.
        result["stock_check"] = base["placement"]
        if not any("configuration" in s for s in result["mounts"].values()):
            for key in ("placement", "parts", "routes", "dimensions", "scope"):
                result[key] = base[key]
    result["stock_gaps"] = failures
    return handoff.attach(result, project, result["kept_standard"], exchange)


def module(request, *, frozen=None):
    result = modules.select({"modules": [], **request})
    if result["state"] == "pass":
        return result
    project = mounts.fingerprint(request)
    doc = request["document"]
    name = doc.get("id") or doc.get("root") or "module"
    wish = handoff.missing(
        project,
        name,
        "module",
        "No supplied package satisfies the transfer and placement",
        document=doc,
        placement=request["placement"],
        trials=result["trials"],
    )
    result["wishes"] = {name: wish}
    return handoff.attach(
        result, project, [], handoff.dispatch(project, result["wishes"], frozen=frozen)
    )


def _sketch(request, geometry, result, *, frozen=None):
    """Envelope-only planning never suffices as a physical kit binding."""
    project = mounts.fingerprint(request)
    parts = geometry.get("parts") or request.get("nodes", [])
    routes = geometry.get("routes") or request.get("edges", [])
    wishes = {}
    for row in parts:
        if row["kind"] == "port":
            continue
        key = row["id"]
        related = [
            edge
            for edge in routes
            if any(edge[side].partition(".")[0] == key for side in ("from", "to"))
        ]
        wishes[key] = handoff.missing(
            project,
            key,
            row["kind"],
            "Envelope only. Resolve the registered seat, height and mounting grid",
            datum=row,
            rays=related,
            board_mm=geometry.get("dimensions", request.get("board_mm")),
        )
    if not wishes:
        return result
    result["physical_state"] = "unknown"
    result["wishes"] = wishes
    return handoff.attach(
        result, project, [], handoff.dispatch(project, wishes, frozen=frozen), physical=False
    )


def propose(request, *, frozen=None):
    from hksop.design import synthesis

    result = synthesis.propose(request)
    if result.get("design") and result.get("placement") != "pass":
        geometry = mounts.exact(result["design"]["views"]["layout"]["payload"])
        return _sketch(request, geometry, result, frozen=frozen)
    return result
