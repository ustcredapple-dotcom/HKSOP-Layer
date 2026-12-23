"""Generate ray-preserving modular candidates before any physical kit is committed."""

import math
from itertools import groupby, product

from hksop.language import core

from .intent import add, angle, axis, dot, relative, scale, turn
from .paths import DIRECTIONS, envelope, hit, incoming, mechanical_yaw, return_point
from .units import DM, LARGE_DM, LENS, MODULATOR, Parts, clock


def label(n, suffix):
    return f"U{n:03d}_" + suffix


def train(m, goal, points, powers, *, start=None):
    core.check(
        all(math.dist(x[1], y[1]) > 1e-5 for x, y in zip(points, points[1:])),
        "Zero-length optical segment at " + goal.port,
    )
    m.trains.append(dict(goal=goal, visits=points, powers=powers, start=start))


def entrance(g, fold, join, distance):
    if join is not None:
        return join
    if fold is not None:
        return fold
    return add(g.point, g.k, -distance)


def relay(m, prefix, rays, head, u):
    """Match the signed transverse order separation at a thin relay after a common AOM.

    Use one acoustic origin. Infer the power needed to match the second chief ray.
    Keep order-specific mode differences as residuals. No fitting of independent
    output q values at a shared input is allowed.
    """
    core.check(len(rays) <= 2, "More than two orders need an explicit multi-order system")
    v = turn(u)
    last = add(head, u, -75)
    aom = add(last, u, -75)
    main = rays[0].goal
    r0 = next((r for r in rays if not r.goal.v.get("freqShift", 0)), None)
    if len(rays) > 1:
        core.check(r0 is not None, "A multi-order AOM needs a zero-order reference")
        ray = rays[1]
        cross = hit(ray.entrance, ray.approach, last, u)
        displacement = dot(relative(last, cross), v)
        slope = dot(v, ray.approach) / dot(u, ray.approach)
        core.check(
            abs(displacement) > 1e-6,
            "Coincident relay spots require another relay plane",
        )
        power = 1 / 75 - slope / displacement
    else:
        power = 0.0
    az = angle(u)
    # A real AOM must provide the specified frequency and angle together.
    # The mounting record alone cannot establish this transfer.
    mod = m.single(
        prefix + "_rf",
        "aom",
        aom,
        MODULATOR,
        az,
        side=75,
        reason="Calibrate the order angles, frequency, RF settings, efficiency and unused orders",
    )
    lens = m.single(prefix + "_relay", "lens", last, LENS, az)
    first = add(aom, u, -75)
    lead = m.single(prefix + "_feed", "lens", first, LENS, az)
    shaping = 0.0
    if main.modes():
        q = next(iter(main.modes().values())) - math.dist(last, head) - rays[0].distance
        q = 1 / (1 / q + power) - 150
        shaping = -(1 / q).real
    return lead, mod, lens, {lead[0]: shaping, lens[0]: power}


def feed(m, name, group, port, hand, shared=False, elbow=0):
    """Design one arm per colour, upstream of the shared combiner or final fold."""
    first = group[0]
    main = first.goal
    head = first.entrance
    u = first.approach
    core.check(abs(u[2]) < 1e-7, "A steering pair requires an in-plane feed")
    station = add(head, u, -port)
    optics = []
    powers = {}
    if any(t.goal.v.get("freqShift", 0) for t in group):
        lead, mod, lens, powers = relay(m, name, group, head, u)
        optics = [lead, mod, lens]
        station = add(lead[1], u, -port)
    elif not shared and main.modes() and envelope(main, first.distance + port) > 4:
        # A fixed telescope reduces the required diameter inside a steering pair.
        # A single collimating lens suffices for short Rayleigh ranges.
        far = add(head, u, -75)
        outer = m.single(name + "_objective", "lens", far, LENS, angle(u))
        q = next(iter(main.modes().values())) - first.distance - 75
        if abs(q.real) > q.imag:
            powers[outer[0]] = -(1 / q).real
            optics = [outer]
        else:
            near = add(far, u, -125)
            inner = m.single(name + "_expander", "lens", near, LENS, angle(u))
            powers[inner[0]] = 1 / 25
            powers[outer[0]] = 1 / 100
            optics = [inner, outer]
        station = add(optics[0][1], u, -port)
    elif main.modes() and abs(next(iter(main.modes().values())).imag) < 100:
        far = add(head, u, -75)
        outer = m.single(name + "_objective", "lens", far, LENS, angle(u))
        q = next(iter(main.modes().values())) - first.distance - 75
        powers[outer[0]] = -(1 / q).real
        optics = [outer]
        station = add(far, u, -port)
    station = add(station, u, -math.remainder(dot(station, u), 25))
    if elbow:
        from_side = scale(turn(u), elbow)
        optics.insert(0, m.fold(name + "_approach", station, from_side, u))
        station = add(station, from_side, -100)
        u = from_side
    # Select the larger adjustable head if a 45-degree projection is
    # wider than half an inch. Do not substitute a fixed mirror for steering.
    wide = not shared and envelope(main, first.distance + 75) > 4.45
    arm = m.arm(name, station, u, hand, wide)
    m.arms[name].update(targets=[r.goal.port for r in group])
    for ray in group:
        active = optics[:]
        if ray is not first:
            lens = optics[-1]
            pt = hit(ray.entrance, ray.approach, lens[1], first.approach)
            active[-1] = lens[0], pt
        ray.arm = arm + active
        ray.powers = powers


def delivery(b, n, u, d, side, separation, hand, port, ret, compact=False, bypass=None):
    m = Parts()
    prefix = label(n, "")
    rays = incoming(b, u, d, separation, side)
    first = rays[0]
    if first.fold:
        m.fold(prefix + "exit", first.fold, u, first.goal.k, compact=compact)
    # Share a coaxial expander when *both* colours require the larger
    # aperture. The common focal powers are conditional on an achromat.
    common = {}
    expand = []
    if (
        first.combiner
        and not first.fold
        and d >= 375
        and all(
            x.goal.modes()
            and math.dist(x.combiner, first.combiner) < 1e-6
            and math.dist(x.goal.k, u) < 1.0e-8
            and envelope(x.goal, d) > 4
            for x in rays
        )
    ):
        for index, (travel, power) in enumerate(((75, 1 / 25), (200, 1 / 100))):
            key = prefix + "shared" + str(index + 1)
            expand.append(m.single(key, "lens", add(first.combiner, u, travel), LENS, angle(u)))
            common[key] = power
    if first.combiner:
        wide = not common and any(
            envelope(r.goal, math.dist(r.goal.point, r.combiner) + 75) * math.sqrt(2)
            + math.dist(first.combiner, r.combiner)
            > 12.65
            for r in rays
        )
        ref = LARGE_DM if wide else DM
        m.single(
            prefix + "join",
            "dichroic",
            first.combiner,
            ref,
            clock(ref, side, u),
            side=75 if wide else 50,
        )
    for r in rays:
        r.entrance = entrance(r.goal, r.fold, r.combiner, d)
        r.tail = []
        if r.combiner:
            r.tail.append((prefix + "join", r.combiner))
        r.tail.extend(expand)
        if r.fold:
            r.tail.append((prefix + "exit", r.fold))
        terminal = prefix + "target" + str(len(m.ports) + 1)
        m.ports[terminal] = r.goal.point
        r.tail.append((terminal, r.goal.point))
        points = [r.entrance] + [p for _, p in r.tail]
        r.distance = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
    for i, (_, members) in enumerate(
        groupby(sorted(rays, key=lambda t: t.goal.wavelength), lambda r: r.goal.wavelength)
    ):
        elbow = bypass[1] if bypass and bypass[0] == i else 0
        feed(
            m,
            prefix + "arm" + str(i + 1),
            list(members),
            port,
            hand[i],
            bool(common),
            elbow,
        )
    retro = return_point(b, ret)
    if retro:
        parent = next(r.goal for r in rays if r.goal.port in b.returns)
        target = b.returns[parent.port]
        m.fold(prefix + "return", retro, parent.k, target.k)
    for r in rays:
        train(m, r.goal, r.arm + r.tail, {**r.powers, **common})
        if r.goal.port in b.returns:
            goal = b.returns[r.goal.port]
            terminal = prefix + "target" + str(len(m.ports) + 1)
            m.ports[terminal] = goal.point
            core.check(
                math.dist(axis(r.goal.point, retro), r.goal.k) < 1.0e-6
                and math.dist(axis(retro, goal.point), goal.k) < 1.0e-6,
                "Return rays do not share a hit",
            )
            train(
                m,
                goal,
                [r.tail[-1], (prefix + "return", retro), (terminal, goal.point)],
                {},
                start=r.goal.port,
            )
    return m


def receivers(b, n, origin):
    """A conditional collection route, with real folds and a required camera at its flange."""
    first = b.chief
    p = first.point
    k = first.k
    core.check(origin is not None, "Need a sample origin to propose collection optics")
    core.check(
        all(math.dist(g.k, k) < 1e-8 and math.dist(g.point, p) < 1e-6 for g in b.legs),
        "Non-coincident imaging ports require separate relays",
    )
    prefix = label(n, "")
    for path in (125, 175, 225, 275, 325):
        last = add(p, k, -path)
        bends = [last]
        if abs(last[2] - origin[2]) > 100:
            drop = (*origin[:2], last[2])
            corners = [(drop[0], last[1], last[2]), (last[0], drop[1], last[2])]
            corner = min(
                corners,
                key=lambda q: abs(dot(k, axis(q, last))) if math.dist(q, last) > 1 else 2,
            )
            bends = [drop, corner, last] if math.dist(drop, corner) > 55 else [drop, last]
        if min(math.dist(a, c) for a, c in zip([origin] + bends, bends + [p])) < 60:
            continue
        m = Parts()
        obj = prefix + "object"
        m.ports[obj] = origin
        steps = [(obj, origin)]
        view = axis(origin, bends[0])
        front = add(origin, view, math.dist(origin, bends[0]) * 0.5)
        if abs(view[2]) < 1e-8:
            objective = m.single(prefix + "objective", "lens", front, LENS, angle(view))
        else:
            objective = m.place(
                prefix + "objective",
                "objective",
                front,
                intent="Collection axis, NA, lens prescription and working distance need confirmation",
            )
        steps.append(objective)
        for i, (a, t, c) in enumerate(zip([origin] + bends, bends, bends[1:] + [p])):
            steps.append(m.fold(prefix + "bend" + str(i + 1), t, axis(a, t), axis(t, c)))
        back = add(p, k, -75)
        if abs(k[2]) < 1.0e-8:
            tube = m.single(prefix + "image", "lens", back, LENS, angle(k))
        else:
            tube = m.place(prefix + "image", "lens", back, intent="Tilted imaging tube")
        steps.append(tube)
        sensor = m.place(
            prefix + "sensor",
            "camera",
            p,
            intent="Flange datum, active plane, focus and mount need confirmation",
        )
        steps.append(sensor)
        q = next(iter(first.modes().values()), complex(0, 1)) - 75
        powers = {objective[0]: 1 / math.dist(origin, front), tube[0]: -(1 / q).real}
        for g in b.legs:
            train(m, g, steps, powers)
        yield m


def options(b, n, origin):
    if b.chief.role == "receive":
        yield from receivers(b, n, origin)
        return
    g = b.chief
    colours = len(set(p.wavelength for p in b.legs))
    straight = next((a for a in DIRECTIONS if math.dist(g.k, a) < 1e-8), None)
    approaches = (
        [straight, turn(straight), scale(turn(straight), -1)]
        if straight
        else sorted(
            (a for a in DIRECTIONS if dot(a, g.k) < 0.95 and dot(a, g.k) > -0.97),
            key=lambda a: abs(dot(a, g.k)),
        )
    )
    # Prefer folds in the registered pitch range, retaining an explicit
    # Creator request even when *every* approach needs a larger tilt.
    if abs(g.k[2]) > 0.01:
        feasible = [u for u in approaches if abs(mechanical_yaw(u, g.k)[1]) <= 22.5]
        approaches = feasible or approaches
    for d, u in product(range(150, 626, 25), approaches):
        # Align the feed face to the dominant 25 mm lattice where possible.
        distance = d
        if u == straight:
            distance = d + math.remainder(dot(g.point, u) - d, 25)
        else:
            v = turn(u)
            if abs(dot(v, g.k)) > 0.25:
                distance = d + math.remainder(dot(add(g.point, g.k, -d), v), 25) / dot(v, g.k)
        sides = [turn(u)] if colours == 1 else [turn(u), scale(turn(u), -1)]
        for side, hand in product(sides, product((1, -1), repeat=colours)):
            for sep, port in ((100, 100), (175, 75), (75, 150)):
                if (colours == 1 or u == straight) and sep == 175:
                    continue
                yield delivery(b, n, u, distance, side, sep, hand, port, 275)
                if (
                    abs(g.k[2]) < 1.0e-7
                    and sep == 100
                    and any(t.v.get("freqShift", 0) for t in b.legs)
                ):
                    choices = sorted({t.wavelength for t in b.legs})
                    shifted = next(t.wavelength for t in b.legs if t.v.get("freqShift", 0))
                    for sign in (-1, 1):
                        yield delivery(
                            b,
                            n,
                            u,
                            distance,
                            side,
                            sep,
                            hand,
                            port,
                            275,
                            bypass=(choices.index(shifted), sign),
                        )
                if abs(g.k[2]) > 0.01:
                    yield delivery(b, n, u, d, side, sep, hand, port, 275, compact=True)
