"""Finite joint coverage and inverse witnesses for polynomial control maps."""

from fractions import Fraction as Q
from math import isqrt

from hksop.engine.polynomial import bounds, derivative, value


def _axes(poly):
    return {i for powers in poly for i, k in enumerate(powers) if k}


def _replace(items, i, item):
    return items[:i] + (item,) + items[i + 1 :]


def _affine(poly):
    if len(_axes(poly)) != 1 or any(sum(k) > 1 for k in poly):
        return None
    i = next(iter(_axes(poly)))
    slope = next(c for k, c in poly.items() if k[i])
    offset = poly.get((0,) * len(next(iter(poly))), Q(0))
    return i, slope, offset


def _triangular(first, second, polys, box, ranges):
    """A unique first setting and a second continuous monotone response.

    On each slice the image is the interval between endpoint responses.
    Intersect those images across the requested first coordinate, preserving
    the correlation through the shared actuator.
    """
    affine = _affine(polys[first])
    if affine is None:
        return None
    i, gain, offset = affine
    dependent = polys[second]
    rest = _axes(dependent) - {i}
    if len(rest) > 1:
        return None
    x = tuple(sorted((v - offset) / gain for v in ranges[first]))
    restricted = _replace(box, i, x)
    if rest:
        j = next(iter(rest))
        dlo, dhi, _ = bounds(derivative(dependent, j), restricted)
        if dlo < 0 < dhi:
            return None
        a, b = box[j] if dlo >= 0 else reversed(box[j])
        low = bounds(dependent, _replace(restricted, j, (a, a)))
        high = bounds(dependent, _replace(restricted, j, (b, b)))
    else:
        low = high = bounds(dependent, restricted)
    left, right = low[1], high[0]
    exact = low[2] and high[2]
    a, b = ranges[second]
    ok = left <= a and b <= right
    result = dict(
        state="pass" if ok else "fail" if exact else "unknown",
        across=first,
        component=second,
        exact=exact,
        common_range=[left, right] if left <= right else [],
    )
    if not ok:
        for val in x:
            sl = bounds(dependent, _replace(box, i, (val, val)))
            if a < sl[0] or b > sl[1]:
                result.update(
                    state="fail",
                    counterexample={first: offset + gain * val, second: a if a < sl[0] else b},
                    enclosure_at_counterexample=sl[:2],
                )
                break
    return result


def coverage(polys, box, ranges):
    """Answer a Cartesian-product query, never by multiplying marginal ranges."""
    varying = []
    for name, (a, b) in ranges.items():
        lo, hi, exact = bounds(polys[name], box)
        if a < lo or b > hi:
            return dict(state="fail", counterexample={name: a if a < lo else b}, enclosure=[lo, hi])
        if lo != hi:
            if not exact:
                return dict(state="unknown", reason="enclosure only for " + name)
            varying.append(name)
    if len(varying) <= 1:
        return dict(state="pass", method="continuous scalar image")
    if len(varying) == 2:
        first, second = varying
        proof = _triangular(first, second, polys, box, ranges)
        if proof is None:
            proof = _triangular(second, first, polys, box, ranges)
        if proof is not None:
            return proof
    return dict(state="unknown", reason="no joint coverage proof for this response")


def _root(fn, a, b, goal, tolerance):
    """Try rational linear/quadratic roots, then seek a point by bisection.

    Interpolated candidates must always be evaluated in the original graph.
    Failure to find one is inconclusive for more general functions.
    """
    mid = (a + b) / 2
    fa, fm, fb = fn(a) - goal, fn(mid) - goal, fn(b) - goal
    for x, err in ((a, fa), (b, fb), (mid, fm)):
        if abs(err) <= tolerance:
            return x
    # Express the interpolant in the coordinate u = (x-a)/(b-a).
    c2 = 2 * (fa + fb - 2 * fm)
    c1 = fb - fa - c2
    if not c2 and c1:
        roots = [-fa / c1]
    else:
        roots = []
        delta = c1 * c1 - 4 * c2 * fa
        if c2 and delta >= 0:
            d = Q(isqrt(delta.numerator), isqrt(delta.denominator))
            if d * d == delta:
                roots = [(-c1 + s * d) / (2 * c2) for s in (-1, 1)]
    for u in roots:
        if 0 <= u <= 1:
            x = a + u * (b - a)
            if abs(fn(x) - goal) <= tolerance:
                return x
    if fa * fb > 0:
        return None
    for _ in range(64):
        mid = (a + b) / 2
        err = fn(mid) - goal
        if abs(err) <= tolerance:
            return mid
        if fa * err < 0:
            b = mid
        else:
            a, fa = mid, err
    return None


def seek(polys, box, nominal, stage):
    """Fix uniquely determined axes before searching remaining scalar slices."""
    targets = stage["targets"]
    tolerances = stage.get("tolerance", {})
    point, locked = nominal, set()
    for name, goal in targets.items():
        affine = _affine(polys[name])
        if affine and not tolerances.get(name, 0):
            i, gain, offset = affine
            x = (goal - offset) / gain
            if not box[i][0] <= x <= box[i][1] or (i in locked and x != point[i]):
                return "fail", None, name
            locked.add(i)
            point = _replace(point, i, x)
    restricted = tuple((x, x) if i in locked else box[i] for i, x in enumerate(point))
    for name, goal in targets.items():
        poly = polys[name]
        tol = tolerances.get(name, 0)
        lo, hi, _ = bounds(poly, restricted)
        if goal + tol < lo or goal - tol > hi:
            return "fail", None, name
        if abs(value(poly, point) - goal) <= tol:
            continue
        free = _axes(poly) - locked
        for i in sorted(free, reverse=True):
            x = _root(lambda y: value(poly, _replace(point, i, y)), *box[i], goal, tol)
            if x is not None:
                point = _replace(point, i, x)
                break
    for name, goal in targets.items():
        if abs(value(polys[name], point) - goal) > tolerances.get(name, 0):
            return "unknown", None, name
    return "candidate", point, None
