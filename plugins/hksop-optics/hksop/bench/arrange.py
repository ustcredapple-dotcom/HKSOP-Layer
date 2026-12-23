"""Bounded layout search. Envelopes reject poor options but never qualify clearance."""

import math
from dataclasses import dataclass
from itertools import combinations

from hksop.language import core

from .intent import add, cluster, dot, relative
from .routing import options
from .units import Parts, heading, local


def overlap(a, b, tol=1.0e-4):
    return (
        min(a[3], b[3]) - max(a[0], b[0]) > tol
        and min(a[4], b[4]) - max(a[1], b[1]) > tol
        and min(a[5], b[5]) - max(a[2], b[2]) > tol
    )


def box(points):
    return tuple(f(v) for f in (min, max) for v in zip(*points, strict=True))


def clips(p, q, b, r=0):
    """Liang-Barsky slab test for the whole finite segment, including endpoints."""
    lo, hi = 0.0, 1.0
    for i in range(3):
        if min(p[i], q[i]) > b[i + 3] + r or max(p[i], q[i]) < b[i] - r:
            return False
        d = q[i] - p[i]
        if abs(d) < 1e-12:
            continue
        a = (b[i] - p[i] - r) / d
        c = (b[i + 3] - p[i] + r) / d
        if a > c:
            a, c = c, a
        lo = max(lo, a)
        hi = min(hi, c)
        if lo > hi:
            return False
    return True


def separation(a, b, c, d):
    """Minimum distance between closed segments, including parallel/zero-length cases."""
    u, v, w = relative(a, b), relative(c, d), relative(c, a)
    A, B, C = dot(u, u), dot(u, v), dot(v, v)
    D, E = dot(u, w), dot(v, w)
    if min(A, C) < 1.0e-16:
        raise ValueError("Degenerate beam segment")

    def clamp(x):
        return min(1, max(0, x))

    den = A * C - B * B
    # Project the unconstrained solution and then re-solve on the active boundary.
    t = clamp((B * E - C * D) / den) if den > 1.0e-13 * A * C else 0
    z = (E + B * t) / C
    if z < 0 or z > 1:
        z = clamp(z)
        t = clamp((B * z - D) / A)
    p = add(a, u, t)
    return math.dist(p, add(c, v, z)), p, t, z


def plate_box(row):
    w, h, t = row["size_mm"]
    origin = row["world_mm"]
    u = heading(row["yaw_deg"])
    a, b = local(origin, w, 0, u), local(origin, 0, h, u)
    lo = local(origin, w, h, u)
    return box([origin, a, b, (*lo[:2], lo[2] - t)])


def extent(row):
    pos = row["center_mm"]
    # Conservative planning reservations for a free support and a registered kit.
    span, up, down = {
        "camera": (34, 45, 57),
        "mirror": (26, 34, 62.5),
        "source": (37, 45, 62.5),
        "aom": (43, 26, 62.5),
        "detector": (26, 46, 62.5),
        "objective": (24, 24, 24),
    }.get(row["kind"], (22, 28, 62.5))
    if "adjustments" in row:
        span, up, down = 48, 50, 87.5
    return (
        pos[0] - span,
        pos[1] - span,
        pos[2] - down,
        pos[0] + span,
        pos[1] + span,
        pos[2] + up,
    )


def segments(plan):
    seen = set()
    for path in [f["visits"] for f in plan.trains] + list(plan.meters):
        for (a, p), (b, q) in zip(path, path[1:]):
            if (p, q) in seen:
                continue
            seen.add((p, q))
            yield a, p, b, q, box([p, q])


def union(plans):
    m = Parts()
    for p in plans:
        for key in ("stations", "boards", "arms", "ports"):
            d = getattr(m, key)
            source = getattr(p, key)
            core.check(d.keys().isdisjoint(source), "A station belongs to two modules")
            d.update(source)
        m.trains.extend(p.trains)
        m.meters.extend(p.meters)
    return m


@dataclass
class Trial:
    design: Parts
    boxes: dict
    rays: list
    cost: float
    details: dict


def fixture_data(frame):
    rows = frame["occurrences"]
    largest = max(
        (rows[k]["bounds_mm"] for k in frame["plates"]),
        key=lambda b: (b[3] - b[0]) * (b[4] - b[1]),
    )
    x, y, _, w, h, _ = largest
    # Small gridded components are obstacles too. A pattern alone never grants a support.
    planes = [
        k
        for k in frame["plates"]
        if math.prod(rows[k]["bounds_mm"][i + 3] - rows[k]["bounds_mm"][i] for i in (0, 1))
        >= (w - x) * (h - y) * 0.15
    ]
    return largest, planes


def holes(frame, plates):
    result = []
    for key in plates:
        r = frame["occurrences"][key]
        for grid in r["grids"]:
            if not all(abs(x - 25) < 1e-5 for x in grid["step_mm"]):
                continue
            result.append(
                (
                    key,
                    r["bounds_mm"][5],
                    {(round(x, 3), round(y, 3)) for x, y in grid["xy_mm"]},
                )
            )
    return result


def datum_fit(board, surfaces):
    x, y, z = board["world_mm"]
    w, h, t = board["size_mm"]
    u = heading(board["yaw_deg"])
    for key, height, sites in sorted(surfaces, key=lambda row: -row[1]):
        gap = z - height
        if not 8 <= gap <= 28:
            continue
        if min(w, h) < 100:
            continue
        score = 0
        for a, b in (
            (12.5, 12.5),
            (w - 12.5, h - 12.5),
            (w - 12.5, 12.5),
            (12.5, h - 12.5),
        ):
            q = local((x, y, z), a, b, u)
            score += tuple(round(v, 3) for v in q[:2]) in sites
        if score >= 3:
            board["size_mm"][2] = gap
            return key
    return None


def local_screen(m, largest, surfaces, fixture):
    bases = {k: datum_fit(m.boards[k], surfaces) for k in m.arms}
    boards = {k: plate_box(v) for k, v in m.boards.items()}
    free = {k: extent(v) for k, v in m.stations.items() if "board" not in v}
    modules = {}
    for k, b in boards.items():
        height = 110 if k in m.arms else 105
        modules[k] = (*b[:5], b[5] + height)
    modules.update(free)
    rays = list(segments(m))
    owners = {k: r.get("board", k) for k, r in m.stations.items()}
    strikes = 0
    for a, p, b, q, _ in rays:
        for group, v in modules.items():
            if group not in (owners.get(a), owners.get(b)) and clips(p, q, v, 2):
                strikes += 1
    conflict = sum(overlap(a, b) for a, b in combinations(modules.values(), 2))
    outside = sum(
        1
        for b in modules.values()
        if b[0] < largest[0]
        or b[1] < largest[1]
        or b[3] > largest[3]
        or b[4] > largest[4]
        or b[2] < largest[5] - 0.01
    )
    active = [(k, v) for k, v in modules.items() if k in m.arms]
    reserved = sum(1 for k, v in active if any(overlap(v, b) for b in fixture))
    contact = sum(
        1 for k, v in modules.items() if k not in m.arms and any(overlap(v, b) for b in fixture)
    )
    structure = 0
    for a, p, b, q, span in rays:
        # Compare routable legs. Forced source/target apertures are tested separately on the B-rep.
        if a in m.ports or b in m.ports:
            continue
        if any(clips(p, q, v, 2) for v in fixture if overlap(span, v, -2)):
            structure += 1
    lifts = sum(not any(overlap((*v[:5], v[5] + 2500), b) for b in fixture) for k, v in active)
    distance = sum(math.dist(p, q) for a, p, b, q, _ in rays)
    details = dict(
        outside=outside,
        arm_overlap=reserved,
        other_overlap=contact,
        possible_shadow=structure,
        internal_overlap=conflict,
        interception=strikes,
        lift=lifts,
        grid_fit=bases,
        length_mm=distance,
    )
    cost = (
        2000000 * outside
        + 1000000 * (conflict + reserved)
        + 180000 * contact
        + 300000 * strikes
        + 60000 * structure
        - 4200 * sum(bool(v) for v in bases.values())
        - 450 * lifts
        + distance / 10
    )
    return Trial(m, modules, rays, cost, details)


def pair(a, b, origin):
    score = 0
    for v in a.boxes.values():
        for w in b.boxes.values():
            if overlap(v, w):
                score += 400000
    for one, two in ((a, b), (b, a)):
        for _, p, _, q, bounds in one.rays:
            for v in two.boxes.values():
                if overlap(bounds, v, -2) and clips(p, q, v, 2):
                    score += 120000
    for _, p, _, q, lo in a.rays:
        for _, s, _, t, hi in b.rays:
            if not overlap(lo, hi, -5):
                continue
            d, z, frac, ratio = separation(p, q, s, t)
            if d < 5 and (origin is None or math.dist(z, origin) > 10):
                score += 85000 if d < 0.01 else 1700
    return score


def refine(batch, frame, test):
    """Never turn bounding box uncertainty into a definite penetration."""
    if not test or any(
        t.details["other_overlap"] == 0
        and not t.details["outside"]
        and not t.details["arm_overlap"]
        for t in batch
    ):
        return
    rows = frame["occurrences"]
    for trial in batch:
        if trial.details["arm_overlap"] or trial.details["outside"]:
            continue
        for key, ext in trial.boxes.items():
            if key in trial.design.arms:
                continue
            candidates = [k for k, r in rows.items() if overlap(ext, r["bounds_mm"])]
            if candidates and all(test(k, ext) for k in candidates):
                trial.cost -= 180000
                trial.details["other_overlap"] -= 1
                trial.details.setdefault("box_clear", []).append(key)


def select(items, origin, frame, clear=None):
    largest, plates = fixture_data(frame)
    surfaces = holes(frame, plates)
    fixture = [v["bounds_mm"] for v in frame["occurrences"].values()]
    groups = cluster(items)
    ranks = {}
    attempts = {}
    for i, b in enumerate(groups):
        batch = []
        for m in options(b, i + 1, origin):
            span = box([r["center_mm"] for r in m.stations.values()])
            active = [v for v in fixture if overlap(v, span, -250)]
            trial = local_screen(m, largest, surfaces, active)
            batch.append(trial)
        core.check(batch, "No compatible approach for " + b.chief.port)
        batch.sort(key=lambda r: r.cost)
        refine(batch, frame, clear)
        batch.sort(key=lambda r: r.cost)
        # Include diverse positions, not just the same footprint with a different clock.
        attempts[i] = len(batch)
        # Retain alternatives with a different emitting edge for the joint search.
        good = [v for v in batch if v.cost < batch[0].cost + 64000]
        ranks[i] = good[:24] + good[24 :: max(1, math.ceil((len(good) - 24) / 96))]
    order = sorted(
        ranks,
        key=lambda i: (
            sum(v.cost < ranks[i][0].cost + 50000 for v in ranks[i]),
            -len(groups[i].legs),
        ),
    )
    from functools import lru_cache

    @lru_cache(None)
    def interaction(i, n, j, k):
        return pair(ranks[i][n], ranks[j][k], origin)

    def price(i, n, current=None):
        total = ranks[i][n].cost
        for j, k in (choices if current is None else current).items():
            if i == j:
                continue
            total += interaction(i, n, j, k) if i < j else interaction(j, k, i, n)
        return total

    def revise(prior):
        best = {}
        for i, n in prior.items():
            best[i] = n
        for iteration in range(5):
            previous = best.copy()
            for i in order if iteration % 2 else order[::-1]:
                best[i] = min(range(len(ranks[i])), key=lambda n: price(i, n, best))
            if previous == best:
                break
        return best

    costs = []
    for direction in (order, order[::-1]):
        states = [(0, {})]
        for i in direction:
            next_states = []
            for cost, state in states:
                for n in range(len(ranks[i])):
                    next_states.append((cost + price(i, n, state), {**state, i: n}))
            next_states.sort(key=lambda x: x[0])
            states = next_states[:12]
            seen = {s[i] for _, s in states}
            for item in next_states[12:]:
                n = item[1][i]
                if n not in seen:
                    states.append(item)
                    seen.add(n)
                if len(states) == 23:
                    break
        for _, state in states[:4]:
            sol = revise(state)
            total = sum((price(i, n, sol) + ranks[i][n].cost) / 2 for i, n in sol.items())
            costs.append((total, sol))
    _, choices = min(costs, key=lambda t: t[0])
    # An exchange of two approaches can remove a crossing even if no single
    # module is able to change sides on its own.
    for i, j in combinations(range(len(groups)), 2):
        n, k = choices[i], choices[j]
        clash = interaction(i, n, j, k)
        if clash < 50000:
            continue
        fixed = {a: x for a, x in choices.items() if a not in (i, j)}
        p1 = sorted((price(i, f, fixed), f) for f in range(len(ranks[i])))
        p2 = sorted((price(j, f, fixed), f) for f in range(len(ranks[j])))
        score = price(i, n, fixed) + price(j, k, fixed) + clash
        for x, r in p1:
            if x + p2[0][0] >= score:
                break
            for y, s in p2:
                if x + y >= score:
                    break
                v = x + y + interaction(i, r, j, s)
                if v < score:
                    choices[i], choices[j], score = r, s, v
    report = {}
    for i, b in enumerate(groups):
        t = ranks[i][choices[i]]
        report[b.chief.port] = dict(
            routes=[p.port for p in b.legs] + [g.port for g in b.returns.values()],
            candidates=attempts[i],
            score=price(i, choices[i]),
            own_score=t.cost,
            **t.details,
        )
    model = union([ranks[i][choices[i]].design for i in ranks])
    model.trim_carriers()
    return model, report
