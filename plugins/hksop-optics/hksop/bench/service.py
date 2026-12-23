"""Board-relative angles, finite crossings and conservative service-path certificates."""

import math
from itertools import combinations

from hksop.language import core

from .arrange import (
    box,
    clips,
    extent,
    fixture_data,
    holes,
    overlap,
    plate_box,
    separation,
)
from .intent import add, dot, relative, turn
from .units import heading, local


def routes(m, origin, profile):
    paths = []
    angles = {}
    seen = set()
    owned = set(m.ports)
    arms = {s: v.get("board") for s, v in m.stations.items() if v.get("board") in m.arms}
    independent = []
    projected = []
    nearby = []

    def arm(a, b):
        return arms.get(a) or arms.get(b)

    def within(p, q, z):
        return min(math.dist(z, p), math.dist(z, q)) > 1e-5

    def transverse(p, q, r, t):
        a, b, c, d = [(*u[:2], 0.0) for u in (p, q, r, t)]
        if min(math.dist(a, b), math.dist(c, d)) < 1e-5:
            return
        dist, xy, s, k = separation(a, b, c, d)
        if dist > 0.001 or min(s, k, 1 - s, 1 - k) < 1e-7:
            return
        h = p[2] + s * (q[2] - p[2])
        g = r[2] + k * (t[2] - r[2])
        if abs(h - g) > 0.001:
            return dict(xy_mm=xy[:2], dz_mm=abs(h - g))

    crossings = []
    filtered = {}
    close = {}
    for path in m.trains:
        br = path["goal"].port
        family = path["visits"][0][0].split("_")[0]
        for (a, x), (b, y), key in zip(
            path["visits"][:-1], path["visits"][1:], path["edges"], strict=True
        ):
            paths.append((family, key, a, x, b, y, br))
            mark = tuple(sorted(tuple(round(t, 3) for t in p) for p in (x, y)))
            if mark in seen or a in owned or b in owned or m.stations[b]["kind"] == "camera":
                continue
            seen.add(mark)
            dx, dy = (y[i] - x[i] for i in range(2))
            length = math.hypot(dx, dy)
            if length <= 0.01:
                continue
            yaw = math.degrees(math.atan2(dy, dx))
            board = m.stations[a].get("board")
            common = board if board and board == m.stations[b].get("board") else None
            err = abs((yaw + 45) % 90 - 45)
            rot = m.boards[common]["yaw_deg"] if common else 0
            angles[key] = dict(
                length_xy_mm=length,
                global_deg=err,
                board=common,
                local_deg=abs((yaw - rot + 45) % 90 - 45) if common else None,
            )
    for i, ((a, x), (b, y)) in enumerate(m.meters, 1):
        key = f"Monitor{i:03d}"
        paths.append((a.split("_")[0], key, a, x, b, y, profile[key]["port"]))
    for a, b in combinations(paths, 2):
        family, i, src, p, dst, q, one = a
        peer, j, other, r, end, t, two = b
        if {src, dst} & {other, end}:
            kind = "connected"
        elif (
            family == peer
            and arm(src, dst)
            and arm(other, end)
            and arm(src, dst) != arm(other, end)
        ):
            kind = "different_inputs"
        elif family == peer:
            kind = "common_module"
        else:
            kind = "unrelated"
        dist, z, u, v = separation(p, q, r, t)
        if (
            kind in ("different_inputs", "unrelated")
            and origin is not None
            and max(math.dist(z, origin), math.dist(add(r, relative(r, t), v), origin)) < 10
        ):
            kind = "target"
        filtered[kind] = filtered.get(kind, 0) + 1
        if kind not in ("unrelated", "different_inputs"):
            continue
        if kind == "different_inputs":
            if dist <= 0.001 and within(p, q, z) and within(r, t, z):
                independent.append(dict(rays=[i, j], point_mm=z))
            continue
        if dist <= 10:
            nearby.append(dict(rays=[i, j], distance_mm=dist))
        if item := transverse(p, q, r, t):
            projected.append(dict(rays=[i, j], **item))
        key = tuple(sorted([family, peer]))
        if key not in close or dist < close[key]["distance_mm"]:
            close[key] = dict(pair=[i, j], ports=[one, two], distance_mm=dist, point_mm=z)
        if dist > 0.001 or min(u, v, 1 - u, 1 - v) < 1.0e-7:
            continue
        item = next((a for a in crossings if math.dist(a["point_mm"], z) < 0.01), None)
        if item is None:
            item = dict(point_mm=z, visits=[], closest_ends=[])
            crossings.append(item)
        item["visits"].append(dict(rays=[i, j], targets=[one, two]))
        for name, point in ((src, p), (dst, q), (other, r), (end, t)):
            if name in m.stations and all(x["key"] != name for x in item["closest_ends"]):
                item["closest_ends"].append(
                    dict(
                        key=name,
                        kind=m.stations[name]["kind"],
                        distance_mm=math.dist(point, z),
                    )
                )
        item["closest_ends"].sort(key=lambda x: x["distance_mm"])

    def fraction(field):
        candidates = [v for v in angles.values() if v[field] is not None]
        total = sum(v["length_xy_mm"] for v in candidates)
        return (
            sum(v["length_xy_mm"] for v in candidates if v[field] <= 0.1) / total if total else None
        )

    return dict(
        angles=angles,
        internal_axial_by_length=fraction("global_deg"),
        on_board_axial=fraction("local_deg"),
        pair_counts=filtered,
        unrelated_crossings=crossings,
        between_inputs=independent,
        projection_only=projected,
        within_10mm=nearby,
        nearest_between_modules=list(close.values()),
        scope="Finite nominal centre lines. Exclude shared endpoints and a 10 mm sample neighbourhood. Within a module, visits are counted separately. The XY length metric merges coincident legs and excludes diagnostic and terminal segments.",
    )


def service(model, frame, inventory, actual, bores=None, mounts=None, feet_check=None):
    plates = holes(frame, fixture_data(frame)[1])
    fixed = {tag: row["bounds_mm"] for tag, row in frame["occurrences"].items()}
    fixed.update(actual)
    for key, row in (mounts or {}).items():
        if "reservation_mm" in row:
            fixed["Support/" + key] = row["reservation_mm"]
    fixed.update(
        {
            "Reserve/" + k: extent(row)
            for k, row in model.stations.items()
            if "Station/" + k not in actual
        }
    )
    whole = box([tuple(b[i : i + 3]) for b in fixed.values() for i in (0, 3)])
    reports = {}
    for key, arm in model.arms.items():
        board = model.boards[key]
        members = [k for k, r in model.stations.items() if r.get("board") == key]
        group = ["Board/" + key, *("Station/" + k for k in members)]
        missing = [k for k in group if k not in actual]
        if missing:
            reports[key] = dict(members=members, missing=missing, proven=False)
            continue
        w, h, t = board["size_mm"]
        base = board["world_mm"]
        u = heading(board["yaw_deg"])
        parts = [(k, actual[k]) for k in group]
        unknown_feet = [k for k in members if not (feet_check or {}).get(k, {}).get("matched")]
        pitch = board["pitch_mm"]
        verified = (bores or {}).get(key, [])

        def located(pt):
            return any(
                math.dist(pt, hole[:2]) < 1e-5
                and abs(2 * hole[2] - board["hole_diameter_mm"]) < 1.0e-5
                for hole in verified
            )

        feet_misses = []
        neighbours = [(k, b) for k, b in fixed.items() if k not in group]
        feet = [pt for k in members for pt in inventory["components"][k].get("holes_mm", [])]
        for pt in feet:
            if not located(local(base, *pt, u)[:2]):
                feet_misses.append(pt)
        sites = []
        for ref, z, pattern in plates:
            if abs(base[2] - t - z) > 0.002:
                continue
            candidates = []
            ox, oy = board["origin_mm"]
            for i in range(1 + round((w - 2 * ox) / pitch)):
                for j in range(1 + round((h - 2 * oy) / pitch)):
                    datum = (i * pitch + ox, j * pitch + oy)
                    pos = local(base, *datum, u)
                    if any(math.dist(p, datum) < 0.001 for p in feet):
                        continue
                    if tuple(round(v, 3) for v in pos[:2]) not in pattern or not located(pos[:2]):
                        continue
                    # A straight vertical approach for a 12 mm tool envelope.
                    if any(
                        b[0] - 6 < pos[0] < b[3] + 6 and b[1] - 6 < pos[1] < b[4] + 6
                        for _, b in parts[1:]
                    ):
                        continue
                    if any(
                        b[0] - 6 < pos[0] < b[3] + 6
                        and b[1] - 6 < pos[1] < b[4] + 6
                        and b[5] > pos[2] + 0.001
                        and b[2] < pos[2] + 75
                        for _, b in neighbours
                    ):
                        continue
                    candidates.append(dict(local_mm=datum, parent_xy_mm=pos[:2]))
            if candidates:
                sites.append(dict(frame=ref, parent_z_mm=z, tool_access_candidates=candidates))

        def hits(offset, delta):
            obstacles = set()
            for _, b in parts:
                corners = (add(b[:3], offset), add(b[3:], offset))
                swept = box([*corners, *(add(q, delta) for q in corners)])
                for k, other in neighbours:
                    seat = abs(b[2] - (base[2] - t)) < 1.0e-5 and abs(other[5] - b[2]) < 1.0e-5
                    if overlap(swept, other, tol=1.0e-5 if seat else -1.0e-5):
                        obstacles.add(k)
            return sorted(obstacles)

        tests = []
        for delta in ((0, 0, 1), (1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0)):
            i = next(i for i, v in enumerate(delta) if v)
            distance = (
                whole[i + 3] - min(b[i] for k, b in parts) + 10
                if delta[i] > 0
                else max(b[i + 3] for k, b in parts) - whole[i] + 10
            )
            vector = tuple(x * distance for x in delta)
            before = (0, 0, 25) if not delta[2] else (0, 0, 0)
            obstacles = hits((0, 0, 0), before) + hits(before, vector)
            tests.append(
                dict(
                    prelift_mm=before,
                    travel_mm=vector,
                    unresolved=sorted(set(obstacles)),
                )
            )
        clear = next((v for v in tests if not v["unresolved"]), None)
        points = []
        area = 100.0
        for face in sites:
            pts = [row["parent_xy_mm"] for row in face["tool_access_candidates"]]
            for a, b, c in combinations(pts, 3):
                span = abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
                if span > area:
                    area = span
                    points = [a, b, c]
        reports[key] = dict(
            members=members,
            unmodeled_fixed_stations=sorted(
                k for k in model.stations if "Station/" + k not in actual
            ),
            reserved_holes_mm=feet,
            observed_interfaces=sites,
            noncollinear_sites_mm=points,
            readback_bores=len(verified),
            missing_foot_bores=feet_misses,
            unmatched_kit_foot=unknown_feet,
            proven=bool(
                clear
                and points
                and feet
                and not feet_misses
                and not unknown_feet
                and not (mounts or {}).get(key, {}).get("job")
            ),
            clear_sweep=clear,
            checks=tests,
            world_mm=base,
            board_matrix=inventory["boards"][key]["matrix"],
            local_port_mm=[dot(relative(base, arm["port_mm"]), e) for e in (u, turn(u), (0, 0, 1))],
            release=False,
            port_mm=arm["port_mm"],
            direction=arm["direction"],
            scope="Continuous AABB sweep against present CAD and provisional reservations. 12 mm diameter by 75 mm straight tool space above each candidate. Contact at the starting datum allowed. Use this same rigid transform on return. Thread, locating pins, wrench reach, fibers, cables, missing parts and manual access remain unverified.",
        )
    return reports


def interfaces(model, frame, machine):
    """Request the missing load path from each proposed carrier to the original fixture.

    Optical targets belong to the carrier top. A matching pad datum underneath
    requires a gridded surface at the same height. Never move the carrier to fit.
    """
    records = {}
    frame_top = []

    def area(tag):
        x, y, _, end, top, _ = frame["occurrences"][tag]["bounds_mm"]
        return (end - x) * (top - y)

    minimum = max(map(area, frame["plates"])) / 10
    for key in frame["plates"]:
        if area(key) < minimum:
            continue
        item = frame["occurrences"][key]
        for row in item["grids"]:
            if min(row["step_mm"]) >= 12:
                sites = {(round(x, 3), round(y, 3)) for x, y in row["xy_mm"]}
                frame_top.append((key, item["bounds_mm"], sites, row["diameter_mm"]))
    frame_top.sort(key=lambda a: (-a[1][5], a[0], a[3]))
    for key, board in model.boards.items():
        limits = plate_box(board)
        w, h, t = board["size_mm"]
        u = heading(board["yaw_deg"])
        origin = board["world_mm"]
        start = local(origin, w / 2, h / 2, u)
        center = (*start[:2], start[2] - t)
        x0, y0 = board["origin_mm"]
        pitch = board["pitch_mm"]
        points = set()
        for i in range(1 + round((w - 2 * x0) / pitch)):
            for j in range(1 + round((h - 2 * y0) / pitch)):
                p = local(origin, x0 + i * pitch, y0 + j * pitch, u)
                points.add(tuple(round(v, 3) for v in p[:2]))
        possible = []
        for tag, b, sites, dia in frame_top:
            if b[5] > center[2] + 0.001:
                continue
            if not all(
                b[i] - 0.001 <= limits[i] and limits[i + 3] <= b[i + 3] + 0.001 for i in (0, 1)
            ):
                continue
            nearby = sorted(
                s
                for s in sites
                if all(limits[i] - 0.001 <= s[i] <= limits[i + 3] + 0.001 for i in (0, 1))
            )
            if len(nearby) < 3:
                continue
            matched = sorted(points & sites)
            gap = max(0.0, center[2] - b[5])
            ready = (
                gap < 0.001
                and len(matched) >= 3
                and any(
                    abs(
                        (y[0] - matched[0][0]) * (z[1] - matched[0][1])
                        - (y[1] - matched[0][1]) * (z[0] - matched[0][0])
                    )
                    > 0.01
                    for y in matched[1:]
                    for z in matched[1:]
                )
            )
            possible.append(
                dict(
                    frame=tag,
                    parent_z_mm=b[5],
                    gap_mm=gap,
                    bores_xy_mm=nearby,
                    bore_diameter_mm=dia,
                    coincident_xy_mm=matched,
                    direct_pattern=ready,
                )
            )
        ref = next(
            (r for r in possible if r["direct_pattern"]),
            possible[0] if possible else None,
        )
        direct = bool(ref and ref["direct_pattern"])
        row = dict(
            board=key,
            center_mm=center,
            footprint_mm=[w, h],
            yaw_deg=board["yaw_deg"],
            proposal=ref,
            job=None,
            installed=False,
            load_verified=False,
        )
        if not direct:
            name = key + "_interface"
            core.check(
                name not in machine["stations"] and name not in machine["ports"],
                "Carrier station already occupied",
            )
            if not ref:
                reason = "No full gridded support under the proposed carrier"
            elif ref["gap_mm"] > 0.001:
                reason = f"Need a registered support across a {ref['gap_mm']:.6f} mm vertical gap"
            else:
                reason = "No verified adapter for this fixture hole pattern"
            row.update(job=name, reason=reason)
            if ref and ref["gap_mm"] > 0.001:
                prism = (*limits[:2], ref["parent_z_mm"], *limits[3:5], center[2])
                row["reservation_mm"] = prism
                row["risks"] = dict(
                    fixture=[
                        name
                        for name, detail in frame["occurrences"].items()
                        if overlap(prism, detail["bounds_mm"])
                    ],
                    boards=[
                        name
                        for name, item in model.boards.items()
                        if name != key and overlap(prism, plate_box(item))
                    ],
                    beams=[
                        b["id"]
                        for b in machine["beams"]
                        if clips(
                            tuple(map(float, b["start_mm"])),
                            tuple(map(float, b["end_mm"])),
                            prism,
                            float(b["radius_mm"]),
                        )
                    ],
                )
            machine["stations"][name] = dict(
                kind="carrier_adapter",
                board=key,
                anchor_mm=[w / 2, h / 2],
                center_mm=center,
                reason=reason,
                intent="Fixed mounting interface below carrier. Check screws, load and access. "
                + core.dumps(row),
            )
        records[key] = row
    return records
