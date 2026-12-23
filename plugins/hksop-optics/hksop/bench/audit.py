"""Finite beam and between-occurrence checks. Preserve incomplete and ambiguous cases."""

from functools import lru_cache
from itertools import combinations

from hksop.language import core

from .arrange import clips, overlap


def beam_check(cad, beams, items, lookup):
    """Use distance to the axis as a conservative capsule screen, then test a flat-ended cylinder."""

    @lru_cache(None)
    def gap(k, start, end):
        edge = cad.segment(start, end)
        return cad.distance(edge, lookup(k))

    @lru_cache(None)
    def test(k, start, end, r):
        tube, _, _ = cad._beam(dict(start_mm=start, end_mm=end, radius_mm=r), set())
        return cad.distance(tube, lookup(k))

    screened = excluded = near = 0
    rows = []
    omitted = []
    for row in beams:
        ray = row["id"]
        if not row["resolved"]:
            omitted.append(ray)
            continue
        start, end = (tuple(float(v) for v in row[field]) for field in ("start_mm", "end_mm"))
        radius = float(row["radius_mm"])
        for k, box in items.items():
            if k in ("Station/" + row["from"], "Station/" + row["to"]):
                excluded += 1
                continue
            if not clips(start, end, box, radius + 2.0):
                screened += 1
                continue
            near += 1
            hit = dict(id=ray, object=k, radius_mm=radius)
            try:
                axis = gap(k, start, end)
                if axis["mm"] > radius + 2 and not axis["inside"]:
                    continue
                hit.update(axis=axis, axis_reserve_mm=round(axis["mm"] - radius, 7))
                if axis["mm"] <= radius + 0.0001 or axis["inside"]:
                    volume = test(k, start, end, radius)
                    hit.update(envelope=volume)
                    hit["state"] = (
                        "contact" if volume["inside"] or volume["mm"] <= 0.00001 else "near"
                    )
                else:
                    hit["state"] = "near"
            except (ValueError, RuntimeError, ArithmeticError) as exc:
                hit.update(state="unknown", reason=str(exc)[:160])
            rows.append(hit)
    core.check(
        screened + excluded + near == (len(beams) - len(omitted)) * len(items),
        "Beam audit discrepancy",
    )
    return dict(
        omitted=omitted,
        total=len(beams),
        aabb_eliminated=screened,
        endpoints_excluded=excluded,
        tested=near,
        distinct_axes=gap.cache_info().misses,
        distinct_tubes=test.cache_info().misses,
        results=rows,
        scope="Finite cylinder versus frame and unrelated modeled objects. 2 mm proximity band. Check optical windows, endpoints, actual beam profile and intended transmissions separately. A contact is not an opacity measurement.",
    )


def bodies(cad, moving, items, lookup):
    """Check distinct components and their neighbours including the immutable frame."""

    from hksop.library.review import intersection_issue

    @lru_cache(None)
    def parts(k):
        obj = lookup(k)
        if not cad.valid_solid(obj):
            return []
        return [(v, cad._bounds(v)) for v in cad.members(obj)]

    def common(k, second):
        result = dict(pair=[k, second], intersections=[], indeterminate=[], tests=0)
        try:
            if not parts(k) or not parts(second):
                result["indeterminate"].append("Open surfaces or invalid geometry")
                result["gap"] = cad.distance(lookup(k), lookup(second))
                return result
            for i, (a, x) in enumerate(parts(k)):
                if not overlap(x, items[second], tol=1e-5):
                    continue
                for j, (b, y) in enumerate(parts(second)):
                    if not overlap(x, y, tol=1e-5):
                        continue
                    forward, reverse = cad._overlap(a, b), cad._overlap(b, a)
                    result["tests"] += 1
                    warning = intersection_issue(k, second, forward, reverse)
                    if warning or min(forward, reverse) > 1e-6:
                        result["indeterminate" if warning else "intersections"].append(
                            dict(
                                bodies=[i, j],
                                common_mm3=[round(forward, 8), round(reverse, 8)],
                                issue=warning,
                            )
                        )
        except (ValueError, RuntimeError, ArithmeticError) as exc:
            result["indeterminate"].append(str(exc)[:160])
        return result

    rows = []
    pairs = 0
    for k, second in combinations(items, 2):
        if k not in moving and second not in moving:
            continue
        pairs += 1
        if overlap(items[k], items[second], tol=1.0e-5):
            rows.append(common(k, second))
    return dict(
        pairs=pairs,
        tested=len(rows),
        results=rows,
        scope="Disjoint AABBs eliminated at 10 nm. Two-order solids intersection above 10^-6 mm³. No frame-frame pairs, intra-kit checks, threads, cable routing, supports without CAD or hardware motion.",
    )


def geometry(fixture, inventory, shapes, bounds):
    from hksop.cad import solids as cad

    def lookup(k):
        return shapes[k] if k in shapes else fixture.shapes[k]

    items = {
        **bounds,
        **{k: v["bounds_mm"] for k, v in fixture.description["occurrences"].items()},
    }
    core.check(
        set(bounds) == set(shapes) and len(items) == len(bounds) + len(fixture.shapes),
        "Incomplete geometry audit",
    )
    return dict(
        beams=beam_check(cad, inventory["beams"], items, lookup),
        bodies=bodies(cad, shapes, items, lookup),
        placement_allowed=False,
        manufacturing_released=False,
    )


def carrier_holes(cad, arms, boards, shapes):
    """Measure each actual subplate's fixture and station bores from its imported STEP."""
    result = {}
    for key in arms:
        item = boards[key]
        base = float(item["world_mm"][2]) - float(item["grid"]["size_mm"][2])
        result[key] = sorted(cad.mounting_holes(shapes["Board/" + key], base=base))
    return result


def foot_patterns(cad, arms, inventory, shapes, bounds):
    """Check actual kit bores at the carrier's upper face, preserving open-shell status."""
    import math

    records = {}
    for k, row in inventory["components"].items():
        tag = "Station/" + k
        if row.get("board") not in arms or tag not in shapes:
            continue
        parent = inventory["boards"][row["board"]]
        z = float(parent["world_mm"][2])
        base_error = bounds[tag][2] - z
        holes = cad.mounting_holes(shapes[tag], base=z)
        missing = []
        targets = []
        for xy in row.get("holes_mm", []):
            spot = tuple(
                sum(float(x) * float(y) for x, y in zip(t, [*xy, 0, 1], strict=True))
                for t in parent["matrix"][:2]
            )
            targets.append(spot)
            if not any(
                math.dist(spot, p[:2]) < 1e-5
                and p[2] * 2 >= float(parent["grid"]["hole_diameter_mm"]) - 0.01
                for p in holes
            ):
                missing.append(spot)
        records[k] = dict(
            expected_xy_mm=targets,
            missing=missing,
            base_error_mm=round(base_error, 7),
            closed=cad._closed(shapes[tag]),
            matched=bool(targets and not missing and abs(base_error) < 0.01),
        )
    return records
