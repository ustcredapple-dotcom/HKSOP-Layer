"""Extract all physical demands after (never inside) the selected realization trial."""

import math
from copy import deepcopy

from hksop import handoff
from hksop.language import core
from hksop.library import directory, mounts
from hksop.realization import clearance, inventory


def _read(folder, name, default=None):
    p = folder / name
    return core.loads(p.read_text(encoding="utf-8")) if p.is_file() else default


def _kind(node, row):
    op = node.get("op", "unknown").removeprefix("bench_")
    if op not in ("kit", "unknown"):
        return op
    try:
        kit = directory.lookup(row.get("record", ""))["entries"].get("kits", {})
    except core.Unknown:
        return "unknown"
    kind = kit.get("layout", {}).get("opticalType")
    return kind if kind and kind != "unsupported" else kit.get("primitive", "unknown")


def _failed(folder, stages):
    reasons = {}
    for row in stages:
        for item in row.get("apertures", {}).values():
            if item["state"] != "pass":
                reasons[item["station"]] = item.get("reason") or "Aperture not proven"
        for key in row.get("projection_only", []):
            reasons[key] = "Open STEP surface needs a verified solid"
    cad = _read(folder, "03-verification.json", {})
    for issue in ("collisions", "internal_collisions", "obstructions"):
        for item in cad.get(issue, []):
            for part in item.get("instances", [item.get("instance")]):
                if part and part != "BOARD":
                    reasons[part.rsplit(".", 1)[0]] = "STEP check: " + issue
    return reasons


def _request(src, folder):
    """Propagate known endpoints in both directions across a fixed space.

    Underdetermined legs remain open work. A catalog centre must not silently
    replace the point specified by incident or exit rays.
    """
    doc, setup = src["document"], src.get("placement", {})
    specs = setup.get("stations", {})
    positions, axes, owners, members, spaces = {}, {}, {}, {}, {}
    for name, row in setup.get("ports", {}).items():
        positions[name] = inventory._xyz(row["point_mm"])
        axes[name] = inventory._xyz(row["dir"])
    for name, node in doc.get("maps", {}).items():
        if node.get("op") == "bench_space":
            spaces[name] = node
        elif node.get("op") not in ("group", "identity") and (
            node.get("op", "").startswith("bench_") or "hardware" in node or name in specs
        ):
            key = node.get("hardware") or name
            if key not in specs and name in specs:
                key = name
            members[key] = node
            for port in node.get("in", []) + node.get("out", []):
                owners[port] = key
    for node in spaces.values():
        a, b = node["in"][0], node["out"][0]
        length = node.get("params", {}).get("length")
        if isinstance(length, str) and length.startswith("@"):
            length = doc.get("factors", {}).get(length[1:], {}).get("value")
        if length is None:
            continue
        for start, end, sign in ((a, b, 1), (b, a, -1)):
            if start in positions and start in axes:
                positions.setdefault(
                    end,
                    [
                        x + sign * float(length) * u
                        for x, u in zip(positions[start], axes[start], strict=True)
                    ],
                )
                axes.setdefault(end, axes[start])
    stations = {}
    for name in sorted(specs.keys() | members.keys()):
        raw, node = specs.get(name, {}), members.get(name, {})
        row = {k: raw[k] for k in ("record", "anchor_mm", "yaw_deg", "motorized") if k in raw}
        row["kind"] = _kind(node, row)
        if "board" in setup:
            row["board"] = "Board"
        hits = [positions[k] for k, v in owners.items() if v == name and k in positions]
        if hits:
            row["center_mm"] = hits[0]
            if any(math.dist(hits[0], p) > inventory.EPS for p in hits[1:]):
                row["reason"] = "Inconsistent incident and exit targets"
        if node.get("op") == "bench_mirror" and any(
            node.get("params", {}).get(k) for k in ("turn", "tilt")
        ):
            row["reason"] = "Explicit mechanical pose required for moving mirror"
        if name not in members:
            row["reason"] = "Unconnected station"
        stations[name] = row
    beams, ports = [], {}
    try:
        radii = clearance.radii(setup, _read(folder, "01-trace.json", {"vectors": {}}))
    except (core.Unknown, ValueError):
        radii = {}
    for name, node in spaces.items():
        a, b = node["in"][0], node["out"][0]
        edge = dict(
            id=name, radius_mm=max(radii.get(a, 0), radii.get(b, 0), setup.get("beam_radius_mm", 0))
        )
        for key, tag, pos in ((a, "from", "start_mm"), (b, "to", "end_mm")):
            if key in owners:
                edge[tag] = owners[key]
            elif key in positions:
                edge[tag] = "port:" + key
                ports[edge[tag]] = positions[key]
            else:
                break
            if key in positions:
                edge[pos] = positions[key]
        else:
            beams.append(edge)
    return mounts.exact(
        dict(
            stations=stations,
            beams=beams,
            ports=ports,
            boards={"Board": setup["board"]} if "board" in setup else {},
        )
    )


def _fallback(src, project, reason):
    """Keep every declared demand visible even if the plan itself was invalid."""
    setup = src.get("placement", {})
    specs = setup.get("stations", {})
    if not isinstance(specs, dict):
        return None
    maps = src["document"].get("maps", {})
    if not isinstance(maps, dict):
        return None
    keys = set(specs)
    linked = {}
    for k, node in maps.items():
        if isinstance(node, dict) and (
            node.get("hardware")
            or (str(node.get("op", "")).startswith("bench_") and node["op"] != "bench_space")
        ):
            key = node.get("hardware") or k
            if isinstance(key, str):
                keys.add(key)
                linked.setdefault(key, {})[k] = node
    if not keys:
        return None
    wishes = {
        k: handoff.missing(
            project,
            k,
            "station",
            reason,
            station_spec=specs.get(k),
            mappings=linked.get(k),
            board=setup.get("board"),
            ports=setup.get("ports"),
        )
        for k in sorted(keys)
        if isinstance(k, str) and k.strip()
    }
    return handoff.attach(
        dict(state="unknown", wishes=wishes), project, [], handoff.dispatch(project, wishes)
    )


def reconcile(original, folder, stages):
    """A successful native scene owns its bindings. Diagnose all remaining cases."""
    req = _read(folder, "resolved.json", original)
    if not isinstance(req.get("document"), dict) or not isinstance(req.get("placement", {}), dict):
        return None
    project = mounts.fingerprint(
        original if req == original else dict(source=original, resolved=req)
    )
    if stages[0]["state"] != "pass":
        return _fallback(req, project, "Solve optical constraints before generating hardware")
    gaps = _failed(folder, stages)
    scene = _read(folder, "02-scene.json")
    if scene and not gaps and stages[-1]["state"] == "pass":
        keys = [s["id"] for s in scene["stations"]]
        return handoff.attach(dict(state="pass"), project, keys, ({}, {}, {}))
    try:
        request = _request(deepcopy(req), folder)
        if not request["stations"]:
            return None
        names = request["stations"]
        for k in names:
            for row in stages:
                why = row.get("reason", "")
                if (f" {k} " in (" " + why + " ") or f" {k}:" in why) and row.get(
                    "state"
                ) != "pass":
                    gaps.setdefault(k, why)
        return inventory.assemble(
            request, project=project, gaps={k: v for k, v in gaps.items() if k in names}
        )
    except (
        ValueError,
        core.Unknown,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        ArithmeticError,
    ) as exc:
        return _fallback(
            req, project, "Physical binding needs review: " + (str(exc) or type(exc).__name__)
        )
