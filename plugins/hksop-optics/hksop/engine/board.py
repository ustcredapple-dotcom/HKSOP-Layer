"""Resolve installation datums and holes. Shared by planar layouts and STEP scenes."""

import math

from hksop.language import core
from hksop.library import directory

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


def turn(x, y, deg):
    a = math.radians(deg)
    return [x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)]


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


def _bounds(row):
    """The post, image centre, box centre and optical centre can all differ."""
    points = []
    for field in ("collisionBoundsMm", "baseBoundsMm"):
        b = row["interface"].get(field)
        if b:
            points.extend(
                _position(row, {"xMm": b[i], "yMm": b[j]})
                for i in ("xMin", "xMax")
                for j in ("yMin", "yMax")
            )
    return [[min(v), max(v)] for v in zip(*points)]


def _check_ports(row, routes):
    """Check rays at the registered optical plane, preserving repeated visits."""
    key, data, yaw = row["id"], row["interface"], row["yaw_deg"]
    mode = data.get("opticalType")
    normal = None
    if mode in ("mirror", "dichroic") and "opticalFrontNormalDeg" in data:
        normal = yaw + number(data["opticalFrontNormalDeg"])
    if mode in ("waveplate", "lens") and "opticalSurfaceAngleDeg" in data:
        normal = yaw + number(data["opticalSurfaceAngleDeg"]) + 90
    if mode == "pbs" and "pbsDiagonalAngleLocalDeg" in data:
        normal = yaw + number(data["pbsDiagonalAngleLocalDeg"]) + 90

    def same(x, y):
        return abs((x - y + 180) % 360 - 180) < _EPS

    incoming, outgoing = [], []
    for edge in routes:
        for side, angles, index in (("to", incoming, 1), ("from", outgoing, 0)):
            if edge[side].partition(".")[0] != key:
                continue
            a, pt = edge["angle_deg"], edge["points_mm"][index]
            angles.append((a, pt))
            exterior = a + 180 * index
            if ports := data.get("openPortsLocalDeg"):
                core.check(
                    any(same(exterior, yaw + number(p)) for p in ports), f"Closed port at {key}"
                )
            if mode == "coupler" and "opticalDirectionDeg" in data:
                core.check(
                    same(exterior, yaw + number(data["opticalDirectionDeg"])),
                    f"Wrong coupling direction at {key}",
                )
            if "incomingAxis" in data.get("opticalGeometryEvidence", {}):
                x, y, _ = data["opticalGeometryEvidence"]["incomingAxis"]
                axis = yaw + math.degrees(math.atan2(number(y), number(x)))
                core.check(index and same(a, axis), f"Wrong dump direction at {key}")
            if normal is None:
                continue
            nx, ny = turn(1, 0, normal)
            dx, dy = (v - c for v, c in zip(pt, row["center_mm"]))
            core.check(abs(dx * nx + dy * ny) < _EPS, f"Port off optical plane at {key}")
            cosine = math.cos(math.radians(a - normal))
            core.check(abs(cosine) > 1e-9, f"Grazing incidence at {key}")
            if mode == "mirror":
                core.check((cosine < 0) == bool(index), f"Mirror back at {key}")
                if index:
                    # One value per arrival, including returns. Use the ray,
                    # not the assembly name or the requested turn angle.
                    edge["incidence_deg"] = abs((a - normal + 90) % 180 - 90)
            if mode != "pbs" and row["outer_radius_mm"]:
                # Outer diameter is an upper bound, never a clear-aperture guarantee.
                core.check(
                    math.hypot(dx, dy) + edge["radius_mm"] / abs(cosine)
                    <= row["outer_radius_mm"] + _EPS,
                    f"Beam outside optic at {key}",
                )
    if normal is None or not incoming or not outgoing:
        return

    def compatible(a, b):
        if mode == "lens":
            # A powered lens can change slope, but a transmitted ray must cross the plane.
            return math.cos(math.radians(a - normal)) * math.cos(math.radians(b - normal)) > 0
        if mode != "mirror" and same(a, b):
            return True
        return mode != "waveplate" and same(b, 2 * normal + 180 - a)

    for group, other in ((incoming, outgoing), (outgoing, incoming)):
        for a, p in group:
            core.check(
                any(math.dist(p, q) < _EPS and compatible(a, b) for b, q in other),
                f"Incorrect {'splitter' if mode == 'pbs' else mode} turn or discontinuous hit at {key}",
            )


# Test functional types when declared. A reference plane is never hardware.
_PRIMITIVES = {
    "mirror": {"mirror"},
    "dichroic": {"mirror"},
    "lens": {"lens", "lens_filter"},
    "pbs": {"beamsplitter"},
    "sampler": {"beamsplitter"},
    "dump": {"terminal"},
    "hwp": {"waveplate"},
    "qwp": {"waveplate"},
    "dual": {"waveplate"},
    "coupler": {"fiber_port"},
    "source": {"source", "fiber_port"},
    "aom": {"modulator"},
}


def prepare(spec, table, dimensions, *, adjustable=None):
    """Bind the public kit data once. Recheck each candidate with fresh hole ownership."""
    core.keys(spec, "stations", "board height_mm occupied_holes_mm")
    supplied = spec.get("board", {})
    core.keys(supplied, "", "pitch_mm origin_mm size_mm hole_diameter_mm")
    if "size_mm" in supplied:
        size = vector(supplied["size_mm"], 3)
        core.check(size[:2] == dimensions and size[2] > 0, "Conflicting board sizes")
    pitch = number(supplied["pitch_mm"]) if "pitch_mm" in supplied else 12.5
    origin = vector(supplied["origin_mm"], 2) if "origin_mm" in supplied else [12.5, 12.5]
    height = number(spec["height_mm"]) if "height_mm" in spec else 62.5
    core.check(
        min(pitch, height, *origin) >= 0.001
        and all(2 * o <= d for o, d in zip(origin, dimensions)),
        "Invalid board grid or height",
    )
    if "hole_diameter_mm" in supplied:
        core.check(
            0 < number(supplied["hole_diameter_mm"]) < min(pitch, 2 * min(origin)),
            "Invalid hole size",
        )
    board = dict(pitch_mm=pitch, origin_mm=origin, size_mm=dimensions)
    occupied = set()
    exclusions = spec.get("occupied_holes_mm", [])
    core.check(isinstance(exclusions, list), "Expected reserved hole coordinates")
    for pt in exclusions:
        _mount(
            dict(
                id="reserved",
                anchor_mm=vector(pt, 2),
                yaw_deg=0,
                interface=dict(mountingHoleOffsetsMm=[dict(xMm=0, yMm=0)]),
            ),
            board,
            occupied,
        )

    stations = spec["stations"]
    core.check(isinstance(stations, dict) and stations.keys() <= table.keys(), "Unknown station")
    rows, missing, unverified = {}, {}, {}
    for key, part in table.items():
        if part["kind"] == "port":
            core.check(key not in stations, f"Reference plane {key} cannot occupy a station")
            continue
        if key not in stations:
            missing[key] = "No HKsop kit binding"
            continue
        station = stations[key]
        core.keys(station, "record", "anchor_mm yaw_deg motorized")
        if "motorized" in station:
            flag = station["motorized"]
            core.check(type(flag) is int and flag in (0, 1), f"Expected motorized=0 or 1 at {key}")
        if adjustable and key in adjustable:
            rows[key] = adjustable[key]
            if rows[key]["mount"]["state"] == "pending":
                unverified[key] = "Reserved for Creator. No installed module yet"
            continue
        ref = core.label(station["record"])
        yaw = number(station.get("yaw_deg", 0))
        anchor = vector(station["anchor_mm"], 2) if "anchor_mm" in station else None
        try:
            kit = directory.lookup(ref)["entries"].get("kits", {})
        except core.Unknown:
            kit = {}
        data = kit.get("layout", {})
        if not (
            data.get("placementAllowed") is True
            and data.get("mountingHoleOffsetsMm")
            and data.get("collisionBoundsMm")
            and data.get("opticalCenterMm")
            and kit.get("opticalAxisHeightMm") is not None
        ):
            missing[key] = f"No permitted 2D kit with complete installation data for {ref}"
            continue
        if "motorized" in station and kit.get("actuation") not in ("motorized", "manual", "fixed"):
            unverified[key] = f"No registered actuation for {ref}"
        if part["kind"] == "dual":
            core.check(
                sum(slot.get("type") == "waveplate" for slot in kit.get("opticalSlots", [])) >= 2,
                f"Two waveplate slots required at {key}",
            )
        diameters = [
            number(slot["diameterMm"])
            for slot in kit.get("opticalSlots", [])
            if slot.get("diameterMm")
        ]
        rows[key] = dict(
            outer_radius_mm=diameters[0] / 2 if len(diameters) == 1 else None,
            id=key,
            record=ref,
            interface=data,
            anchor_mm=anchor,
            yaw_deg=yaw,
            height_mm=number(kit["opticalAxisHeightMm"]),
            actuation=kit.get("actuation"),
            primitive=kit.get("primitive"),
            family=kit.get("family"),
        )

    for key, reason in missing.items():
        require(any(table[key]["size_mm"]), f"{reason} at {key}. Provide size_mm to reserve space.")
    # An unverified drive still has usable geometry and must reserve all its holes.
    missing.update(unverified)

    def check(placed, routes=None):
        used, evidence = occupied.copy(), {}
        for key, template in rows.items():
            if key not in placed:
                continue
            row = template.copy()
            if "motorized" in stations[key] and key not in unverified:
                core.check(
                    stations[key]["motorized"] == int(row["actuation"] == "motorized"),
                    f"Actuation mismatch at {key} ({row['record']})",
                )
            data = row["interface"]
            kind = table[key]["kind"]
            core.check(
                kind not in _PRIMITIVES or row["primitive"] in _PRIMITIVES[kind],
                f"Wrong kit type for {kind} at {key}",
            )
            if kind in ("mirror", "dichroic"):
                core.check(data.get("opticalType") == kind, f"Wrong reflector at {key}")
            if kind in ("sampler", "pbs"):
                other = "pbs" if kind == "sampler" else "npbs"
                core.check(row["family"] != other, f"Wrong splitter type at {key}")
            center = data["opticalCenterMm"]
            if row["anchor_mm"] is None:
                delta = turn(number(center["xMm"]), number(center["yMm"]), row["yaw_deg"])
                row["anchor_mm"] = [v - d for v, d in zip(placed[key], delta)]
            row["center_mm"] = _position(row, center)
            core.check(
                math.dist(row["center_mm"], placed[key]) < _EPS, f"Wrong optical datum at {key}"
            )
            core.check(abs(row["height_mm"] - height) < _EPS, f"Wrong optical height at {key}")
            _mount(row, board, used)
            row["bounds_mm"] = _bounds(row)
            for offset, _ in table[key]["ports"].values():
                core.check(
                    all(
                        lo - _EPS <= point + dx <= hi + _EPS
                        for (lo, hi), point, dx in zip(row["bounds_mm"], row["center_mm"], offset)
                    ),
                    f"Port outside mounted envelope at {key}",
                )
            if routes is not None:
                _check_ports(row, routes)
            del row["interface"]
            evidence[key] = row
        return dict(
            state="unknown" if missing or not rows else "pass",
            stations=evidence,
            missing=missing,
            board=board,
            height_mm=height,
            holes=len(used) - len(occupied),
            occupied_holes_mm=exclusions,
            scope="Nominal 2D mounting, reserved holes and static envelopes only. No optical or STEP release.",
        )

    # Anchor-only inputs give an exact datum. For free stations, the first hole
    # gives a necessary optical-centre phase. The other holes still need checking.
    centers, grids = {}, {}
    for key, row in rows.items():
        data = row["interface"]
        if row["anchor_mm"] is not None:
            centers[key] = _position(row, data["opticalCenterMm"])
        else:
            at_origin = dict(row, anchor_mm=origin)
            center = _position(at_origin, data["opticalCenterMm"])
            first = _position(dict(row, anchor_mm=[0, 0]), data["mountingHoleOffsetsMm"][0])
            grids[key] = ([x - y for x, y in zip(center, first)], pitch)
    return check, centers, grids
