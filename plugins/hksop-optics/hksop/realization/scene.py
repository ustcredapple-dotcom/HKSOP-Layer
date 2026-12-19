"""Resolve world-space rays on one kit-bound graph. No CAD or file access."""

import math
from collections import defaultdict

from hksop.language import core
from hksop.library import kits, records

# Only operations with a defined, nominal world-space ray law are eligible.
_KINDS = {
    "mirror": {"mirror"},
    "kit": {"aperture", "filter", "mirror", "modulator", "terminal", "beamsplitter"},
    "pbs": {"beamsplitter"},
    "lens": {"lens", "lens_filter"},
    "hwp": {"waveplate"},
    "qwp": {"waveplate"},
    "dual": {"waveplate"},
    "isolator": {"isolator"},
    "sampler": {"beamsplitter"},
}
_EPS = 1e-5


def require(condition, message):
    if not condition:
        raise core.Unknown(message)


def number(x):
    v = float(core.number(x))
    core.check(math.isfinite(v) and abs(v) <= 1e6, "Invalid engineering coordinate")
    return v


def vector(x, n):
    core.check(isinstance(x, list) and len(x) == n, f"Expected {n} coordinates")
    return [number(i) for i in x]


def board_spec(data):
    core.keys(data, "size_mm pitch_mm origin_mm hole_diameter_mm")
    w, h, t = vector(data["size_mm"], 3)
    x, y = vector(data["origin_mm"], 2)
    p, d = number(data["pitch_mm"]), number(data["hole_diameter_mm"])
    core.check(
        min(w, h, t, p, d) >= 0.001 and min(2 * x, 2 * y, p) - d >= 0.001,
        "Invalid board or hole size",
    )
    counts = []
    for side, offset in ((w, x), (h, y)):
        count = (side - 2 * offset) / p
        core.check(count >= 0 and abs(count - round(count)) < 1e-8, "Asymmetric hole grid")
        counts.append(round(count) + 1)
    core.check(math.prod(counts) <= 4096, "Board exceeds hole budget")
    return dict(size_mm=[w, h, t], pitch_mm=p, origin_mm=[x, y], hole_diameter_mm=d)


def turn(x, y, deg):
    a = math.radians(deg)
    return [x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)]


def transform(x, y, yaw):
    c, s = turn(1, 0, yaw)
    return [[c, -s, 0, x], [s, c, 0, y], [0, 0, 1, 0], [0, 0, 0, 1]]


def _position(row, xy):
    a, b = turn(number(xy["xMm"]), number(xy["yMm"]), row["yaw_deg"])
    x, y = row["anchor_mm"]
    return [x + a, y + b]


def _mount(row, board, occupied):
    data = row["interface"]
    holes = data.get("mountingHoleOffsetsMm")
    require(holes, "Missing mounting offsets for " + row["id"])
    row["holes_mm"] = []
    pitch = board["pitch_mm"]
    for offset in holes:
        point = _position(row, offset)
        index = tuple(round((v - o) / pitch) for v, o in zip(point, board["origin_mm"]))
        for v, i, origin, span in zip(point, index, board["origin_mm"], board["size_mm"]):
            core.check(
                origin - _EPS <= v <= span - origin + _EPS and abs(v - origin - i * pitch) < _EPS,
                f"{row['id']} misses a board hole at {point}",
            )
        core.check(index not in occupied, f"Shared mounting hole at {point}")
        occupied.add(index)
        row["holes_mm"].append(point)


def _kit(key, spec, index, blocked):
    core.keys(spec, "record", "anchor_mm yaw_deg optical")
    ref = core.label(spec["record"])
    require(ref in index, "Unknown library ID " + ref)
    kit = index[ref]
    require(not blocked[ref], f"{ref} blocked by {blocked[ref]}")
    require(
        kit["type"] == "kit"
        and kit["status"] == "review"
        and kit["geometry"].get("placementAllowed") is True,
        "No placeable reviewed kit for " + ref,
    )
    data = kit["interfaces"]
    require(
        data.get("opticalDatumVerified") is True
        and "opticalCenterMm" in data
        and "opticalAxisHeightMm" in data,
        "Missing verified optical datum for " + ref,
    )
    steps = [a for a in kit["assets"] if a["role"] == "step"]
    require(len(steps) == 1, "Need one current assembly STEP for " + ref)
    registered = data.get("opticalRegistration")
    optical = spec.get("optical", registered)
    require(
        registered is None or optical == registered,
        "Conflicting library optical registration for " + ref,
    )
    if optical is not None:
        core.keys(optical, "step_sha256 members clear_radius_mm")
        require(
            optical["step_sha256"] == steps[0]["sha256"],
            "Optical leaf registration out of date for " + ref,
        )
        ids = optical["members"]
        core.check(
            isinstance(ids, list)
            and 0 < len(ids) <= 8
            and all(type(i) is int and i >= 0 for i in ids)
            and len(set(ids)) == len(ids),
            "Invalid optical solid indices",
        )
        optical = dict(
            members=ids,
            clear_radius_mm=number(optical["clear_radius_mm"]),
            source="library" if registered is not None else "request",
        )
        core.check(optical["clear_radius_mm"] > 0, "Invalid clear radius")
    return dict(
        id=key,
        record=ref,
        name=kit["name"],
        model=kit["model"],
        revision=kit["revision"],
        kind=kit["kind"],
        interface=data,
        asset=steps[0],
        optical=optical,
        yaw_deg=number(spec.get("yaw_deg", 0)),
        limitations=kit["limitations"],
        anchor_mm=vector(spec["anchor_mm"], 2) if "anchor_mm" in spec else None,
        maps=[],
    )


def _kit_axes(row, mapping, doc, physics, incoming):
    """Register one fixed assembly pose and rotate its signed ray basis about the post."""
    key = row["id"]
    params = mapping.get("params", {})
    sku = params.get("kit")
    require(mapping["op"] == "bench_kit" and sku, "Missing explicit kit pose at " + key)
    part = kits.get(sku)
    require(
        "mount_face" not in part,
        "Side or underside mounting requires an explicit support assembly at " + key,
    )
    kinds = {
        "VB6": "mirror",
        "DMT": "beamsplitter",
        "ND": "filter",
        "PEM": "modulator",
        "CH": "modulator",
        "CT20": "terminal",
        "XYC1": "aperture",
        "FM01": "mirror",
        "AC": "filter",
        "LL-UMA1": "filter",
    }
    core.check(
        physics.get("kit_map") == part["sku"] == sku
        and part["kind"] == "kit"
        and row["kind"] == kinds[part["family"]]
        and row["revision"] == part["revision"],
        "Kit identity or revision mismatch at " + key,
    )
    core.check(row["asset"]["sha256"] == part["step_sha256"], "Kit STEP mismatch at " + key)

    def at_point(value):
        if isinstance(value, str) and value.startswith("@"):
            value = doc["factors"][value[1:]]["value"]
        return core.number(value)

    center = params.get("center_um", [0, 0])
    require(
        isinstance(center, list)
        and len(center) == 2
        and not any(at_point(v) for v in center)
        and not at_point(params.get("trim_urad", 0)),
        "Nonzero kit center or trim needs an explicit mechanical pose at " + key,
    )
    core.check(
        float(core.number(params.get("beam_radius_um", 0)) / 1000) <= row["radius_mm"],
        "Physical beam smaller than graph beam at " + key,
    )
    data = row["interface"]

    def xy(offset):
        return [number(offset["xMm"]), number(offset["yMm"])]

    datum = xy(data["opticalCenterMm"]) + [number(data["opticalAxisHeightMm"])]
    core.check(math.dist(datum, vector(part["datum_mm"], 3)) < _EPS, "Kit datum mismatch at " + key)
    holes = sorted(xy(o) for o in data["mountingHoleOffsetsMm"])
    expected = sorted(vector(pt, 2) for pt in part["holes_mm"])
    core.check(
        len(holes) == len(expected)
        and all(math.dist(a, b) < _EPS for a, b in zip(holes, expected)),
        "Kit mounting pattern mismatch at " + key,
    )
    normal, diameter = part["normal"], part["aperture_mm"]
    # Optional redundant interface fields cannot override the registered geometry.
    active = normal is not None
    registered = dict(
        nominalNormal=normal,
        referenceApertureMm=diameter,
        incidentDirection=part["incident"],
        incidentUnitVector=part["incident"],
        activePlaneCenterMm=part["datum_mm"] if active else None,
        bypassPointMm=None if active else part["datum_mm"],
        nominalHousingRadiusLowerBoundMm=part.get("housing_radius_mm"),
        parkedMirrorCenterMm=part.get("parked_center_mm"),
        presetDeg=part.get("preset_deg"),
        baseDeg=part.get("base_deg"),
    )
    core.check(
        data.get("active", active) is active
        and all(
            core.dumps(data[k]) == core.dumps(registered[k])
            for k in data.keys() & registered.keys()
        ),
        "Kit surface registration mismatch at " + key,
    )
    for field, offset in (("opticalFrontNormalDeg", 0), ("opticalSurfaceAngleDeg", 90)):
        if field in data:
            axis = turn(1, 0, number(data[field]) + offset) + [0]
            core.check(
                active and math.dist(axis, vector(normal, 3)) < 1e-7,
                "Kit surface angle mismatch at " + key,
            )
    for hole in data["mountingHoleOffsetsMm"]:
        if "boreDiameterMm" in hole:
            core.check(hole["boreDiameterMm"] == part["bore_mm"], "Kit bore mismatch at " + key)

    def world(direction):
        x, y, z = vector(direction, 3)
        return turn(x, y, row["yaw_deg"]) + [z]

    incident = world(part["incident"])
    core.check(math.dist(incident, incoming) < 1e-7, "Wrong kit incident direction at " + key)
    if "housing_radius_mm" in part:
        core.check(
            row["radius_mm"] <= number(part["housing_radius_mm"]),
            "Beam exceeds housing clearance at " + key,
        )
    if normal is None:
        require(row["optical"] is None, "Parked mirror cannot exempt optical material at " + key)
    else:
        cosine = -sum(a * b for a, b in zip(world(normal), incoming))
        clear = number(diameter) / 2
        if row["optical"]:
            clear = min(clear, row["optical"]["clear_radius_mm"])
        core.check(clear * cosine >= row["radius_mm"], "Insufficient projected aperture at " + key)
    # model.emit assigns ports in kit order. Never sort their names or graph vector IDs.
    row["kit_map"] = sku
    row["incident"] = incident
    row["directions"] = {port: world(axis) for port, axis in part["directions"].items()}
    return list(row["directions"].values())


def _directions(row, op, incoming):
    data = row["interface"]
    if op not in ("mirror", "pbs", "sampler"):
        require(
            "opticalSurfaceAngleDeg" in data, "Missing through-axis orientation at " + row["id"]
        )
        axis = turn(1, 0, row["yaw_deg"] + number(data["opticalSurfaceAngleDeg"]) + 90)
        core.check(
            abs(abs(sum(x * y for x, y in zip(incoming, axis))) - 1) < 1e-7,
            "Beam is off the through axis at " + row["id"],
        )
        return [incoming]
    if op == "mirror":
        require("opticalFrontNormalDeg" in data, "Mirror normal not registered")
        angle = number(data["opticalFrontNormalDeg"])
    else:
        require("pbsDiagonalAngleLocalDeg" in data, "Splitter diagonal not registered")
        angle = number(data["pbsDiagonalAngleLocalDeg"]) + 90
    normal = turn(1, 0, angle + row["yaw_deg"]) + [0.0]
    dot = sum(a * b for a, b in zip(normal, incoming))
    core.check(
        dot < -1e-7 if op == "mirror" else abs(dot) > 1e-7,
        "Backface or grazing incidence at " + row["id"],
    )
    if row["optical"]:
        clear = row["optical"]["clear_radius_mm"] * (abs(dot) if op == "mirror" else 1)
        core.check(clear >= row["radius_mm"], "Insufficient nominal aperture at " + row["id"])
    reflected = [u - 2 * dot * n for u, n in zip(incoming, normal)]
    if op == "mirror":
        return [reflected]
    ports = data.get("openPortsLocalDeg")
    require(
        isinstance(ports, list) and len(ports) >= 3,
        "Missing splitter port directions at " + row["id"],
    )
    faces = [turn(1, 0, number(deg) + row["yaw_deg"]) + [0.0] for deg in ports]
    for direction in ([-v for v in incoming], incoming, reflected):
        hit = next((face for face in faces if math.dist(face, direction) < 1e-7), None)
        core.check(hit is not None, "Beam misses an open splitter port at " + row["id"])
        faces.remove(hit)
    return [incoming, reflected]


def resolve(doc, setup, index, *, incident_radii=None):
    """Propagate in topological order, solving anchor coordinates from ray hits."""
    core.keys(setup, "board ports stations", "beam_radius_mm max_loss")
    board = board_spec(setup["board"])
    radius = min(incident_radii.values()) if incident_radii else number(setup["beam_radius_mm"])
    core.check(radius > 0, "Invalid beam radius")
    root = doc["maps"][doc["root"]]
    ports = setup["ports"]
    core.check(
        isinstance(ports, dict) and ports.keys() == set(root["in"] + root["out"]),
        "Specify exactly the input and output reference planes",
    )
    core.check(
        isinstance(setup["stations"], dict) and len(setup["stations"]) <= 96,
        "Expected at most 96 physical stations",
    )
    rays, targets, owners = {}, {}, {}
    for name, port in ports.items():
        core.keys(port, "point_mm dir")
        pos, axis = vector(port["point_mm"], 3), vector(port["dir"], 3)
        core.check(abs(math.hypot(*axis) - 1) < 1e-8, "Expected unit direction at " + name)
        targets[name] = (pos, axis)
        if name in root["in"]:
            rays[name] = targets[name]
    require(setup["stations"], "A mounted plan needs at least one real kit")
    blocked = records.blockers(index)
    occupied = set()
    stations = {core.ident(k): _kit(k, s, index, blocked) for k, s in setup["stations"].items()}
    channels = defaultdict(list)
    segments = []
    for name in core.validate(doc):
        m = doc["maps"][name]
        op = m["op"].removeprefix("bench_")
        require(
            len(m["in"]) == 1 and (op in _KINDS or op == "space"),
            "Missing world-space ray law for " + name + " (" + op + ")",
        )
        v = m["in"][0]
        pos, axis = rays[v]
        if incident_radii:
            radius = incident_radii[v]
        if op == "space":
            length = m["params"]["length"]
            if isinstance(length, str) and length.startswith("@"):
                length = doc["factors"][length[1:]]["value"]
            length = number(length)
            core.check(length > 0, "A physical leg must have positive length")
            end = [x + length * u for x, u in zip(pos, axis)]
            (out,) = m["out"]
            rays[out] = end, axis
            segments.append(
                dict(id=name, start_mm=pos, end_mm=end, radius_mm=radius, ports=[v, out])
            )
            continue
        key = m.get("hardware") or name
        require(key in stations, "Bind a physical kit for " + str(key))
        row = stations[key]
        physics = index[row["record"]]["physics"]
        allowed = physics.get("candidate_operations", [])
        require("kit_map" not in physics or op == "kit", "Use bench_kit for " + key)
        require(not allowed or m["op"] in allowed, f"Operation {m['op']} not listed for {key}")
        core.check(row["kind"] in _KINDS[op], f"Incompatible kit for {name} ({op})")
        if op == "mirror":
            require(
                not any(m["params"].get(k) for k in ("turn", "tilt")),
                "A moving mirror needs an explicit mechanical pose",
            )
        data = row["interface"]
        local = data["opticalCenterMm"]
        if row["anchor_mm"] is None:
            delta = turn(number(local["xMm"]), number(local["yMm"]), row["yaw_deg"])
            row["anchor_mm"] = [p - d for p, d in zip(pos, delta)]
        center = _position(row, local) + [number(data["opticalAxisHeightMm"])]
        core.check(
            math.dist(pos, center) < _EPS,
            f"Ray misses {key} datum by {math.dist(pos, center):.6g} mm",
        )
        if not row["maps"]:
            row["center_mm"] = center
            row["matrix"] = transform(*row["anchor_mm"], row["yaw_deg"])
            row["radius_mm"] = radius
            _mount(row, board, occupied)
            if row["optical"]:
                core.check(
                    row["optical"]["clear_radius_mm"] >= radius, "Beam exceeds " + key + " aperture"
                )
        row["radius_mm"] = radius
        row["maps"].append(name)
        angle = 0.0
        if op == "mirror":
            nx, ny = turn(1, 0, number(data["opticalFrontNormalDeg"]) + row["yaw_deg"])
            cosine = abs(nx * axis[0] + ny * axis[1])
            angle = math.degrees(math.acos(min(1.0, cosine)))
        elif op == "kit":
            angle = None  # The registered local kit normal defines incidence.
        row.setdefault("incidence_deg", {})[name] = angle
        if op == "kit":
            axes = _kit_axes(row, m, doc, physics, axis)
        else:
            axes = _directions(row, op, axis)
        core.check(len(axes) == len(m["out"]), "Unsupported physical port count")
        for k, u in zip(m["out"], axes):
            rays[k] = center, u
        for port in m["in"] + m["out"]:
            core.check(port not in owners, "Adjacent stations require a propagation leg")
            owners[port] = key
    core.check(all(r["maps"] for r in stations.values()), "Unconnected station")
    w, h, _ = board["size_mm"]
    for name, (point, _) in rays.items():
        core.check(
            -_EPS <= point[0] <= w + _EPS
            and -_EPS <= point[1] <= h + _EPS
            and point[2] > (incident_radii[name] if incident_radii else radius),
            "Beam outside board or strikes surface at " + name,
        )
    errors = {}
    for name in root["out"]:
        p, u = rays[name]
        q, v = targets[name]
        gap = math.dist(p, q)
        angle = math.degrees(2 * math.asin(min(1.0, math.dist(u, v) / 2)))
        errors[name] = dict(position_mm=gap, angle_deg=angle)
        core.check(gap < _EPS and angle < 1e-5, f"{name} residual {gap:.6g} mm, {angle:.6g} deg")
    for seg in segments:
        seg["stations"] = [owners[v] for v in seg["ports"] if v in owners]
        for k in seg["stations"]:
            channels[k].append(seg["id"])
    require(segments, "Define propagation legs between physical ports")
    for row in stations.values():
        row["legs"] = channels[row["id"]]
        require(row["legs"], "Missing physical leg at " + row["id"])
    return dict(board=board, stations=list(stations.values()), beams=segments, residuals=errors)
