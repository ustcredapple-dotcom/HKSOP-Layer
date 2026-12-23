"""Trace reversible ray constraints through a final fold, a combiner and return."""

import math
from dataclasses import dataclass

from hksop.language import core

from .intent import add, axis, dot, reflect, relative, unit

X = (1.0, 0.0, 0.0)
Y = (0.0, 1.0, 0.0)
DIRECTIONS = (X, Y, (-1.0, 0.0, 0.0), (0.0, -1.0, 0.0))


def hit(p, k, q, n):
    """Positive back propagation from p onto the plane through q with normal n."""
    core.check(abs(dot(k, n)) > 1e-6, "Grazing incidence at the proposed plane")
    length = dot(relative(q, p), n) / dot(k, n)
    core.check(length > 0, "A ray hits the back of the optical train")
    return add(p, k, -length)


@dataclass
class Leg:
    goal: object
    entrance: tuple
    approach: tuple
    fold: tuple | None
    combiner: tuple | None
    reflection: bool


def incoming(bundle, u, distance, separation, side):
    """Back-propagate every ray on the same physical fold and dichroic planes."""
    chief = bundle.chief
    chief_pt = add(chief.point, chief.k, -distance)
    fold = math.dist(chief.k, u) > 1e-8
    multiple = any(g.wavelength != chief.wavelength for g in bundle.legs)
    normal = unit(relative(u, chief.k)) if fold else None
    mix = add(chief_pt, u, -separation) if fold else chief_pt
    splitter = unit(relative(side, u))
    visits = []
    for g in bundle.legs:
        if fold:
            last = hit(g.point, g.k, chief_pt, normal)
            k = unit(reflect(g.k, normal))
        else:
            last = g.point
            k = g.k
        reflect_at_join = g.wavelength != chief.wavelength
        if multiple:
            place = hit(last, k, mix, splitter)
            if reflect_at_join:
                k = unit(reflect(k, splitter))
        else:
            place = last
        visits.append(
            Leg(
                g,
                place,
                k,
                last if fold else None,
                place if multiple else None,
                reflect_at_join,
            )
        )
    return visits


def retrace(incident, target, default_distance):
    """Use the intersection for skewed returns, else a positive path-length constraint if given."""
    p, q = incident.point, target.point
    a, b = incident.k, target.k
    sep = relative(p, q)
    sign = dot(a, b)
    den = 1 - sign * sign
    length = default_distance
    if den > 1e-12:
        length = (dot(a, sep) - sign * dot(b, sep)) / den
        core.check(length > 1e-5, "Return intersects behind the source")
    elif incident.modes() and target.modes():
        common = sorted(incident.modes().keys() & target.modes().keys())
        if common:
            key = common[0]
            drift = (target.modes()[key] - incident.modes()[key]).real
            if drift > 1e-5:
                length = (drift - dot(b, sep)) / 2
    mirror = add(p, a, length)
    core.check(
        math.dist(axis(mirror, q), b) < 1e-6,
        "A single return plane cannot meet both rays",
    )
    return mirror


def return_point(b, default_distance):
    points = [
        retrace(p, b.returns[p.port], default_distance) for p in b.legs if p.port in b.returns
    ]
    if not points:
        return None
    if max(math.dist(points[0], p) for p in points) < 0.25:
        return points[0]
    core.check(False, "Different round-trip constraints need independent return branches")


def waist(goal, q):
    w = goal.wavelength * 1.0e-6
    return math.sqrt(w * abs(q) ** 2 / (math.pi * q.imag))


def envelope(goal, distance, fallback=1.5):
    values = [waist(goal, q - t) for q in goal.modes().values() for t in (distance, 0)]
    return max(values) * 1.5 + 0.1 if values else fallback


def mechanical_yaw(incoming, outgoing):
    n = unit(relative(incoming, outgoing))
    return math.degrees(math.atan2(n[1], n[0])), math.degrees(math.atan2(n[2], math.hypot(*n[:2])))
