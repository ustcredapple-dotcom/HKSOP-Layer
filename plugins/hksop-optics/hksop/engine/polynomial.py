"""Exact sparse response polynomials and certified bounds on closed boxes.

A monomial key stores powers in the requested control order. Zero has no terms.
Expansion describes raw scalar values, without wrapping periods, enforcing
constraints or changing domains. The caller decides which expressions to test.
"""

from fractions import Fraction as Q
from functools import cache
from itertools import chain, product
from math import comb, prod

from hksop.language import core

Poly = dict[tuple[int, ...], Q]
_MAX_AXES = 32
_MAX_DEGREE = 16
_MAX_TERMS = 1024
_MAX_BITS = 4096
_MAX_GRID = 8192
_MAX_WORK = 250_000


def _limit(ok):
    if not ok:
        raise core.Unknown("Polynomial complexity limit exceeded")


def _rational(x):
    if type(x) not in (int, Q):
        raise core.Unknown("Expected a known rational value")
    _limit(max(x.numerator.bit_length(), x.denominator.bit_length()) <= _MAX_BITS)
    return x if type(x) is Q else Q(x)


def _collect(terms) -> Poly:
    result = {}
    for powers, coefficient in terms:
        c = _rational(result.get(powers, 0) + coefficient)
        if c:
            _limit(sum(powers) <= _MAX_DEGREE)
            result[powers] = c
            _limit(len(result) <= _MAX_TERMS)
        else:
            result.pop(powers, None)
    return result


def _scaled(poly, factor):
    return _collect((powers, c * factor) for powers, c in poly.items())


def expand(doc, controls: list[str], fields: list[str], *, expressions=None) -> dict[str, Poly]:
    """Expand selected fields and extra named terms from a compiled document.

    Only traverse dependencies of requested values. For example, an unrelated
    polarization component with a variable phase does not prevent power analysis.
    Extra terms use the same fields and factor identifiers as the document.
    """
    _limit(len(controls) <= _MAX_AXES)
    core.check(
        isinstance(fields, list) and all(isinstance(f, str) for f in fields), "Invalid fields"
    )
    factors = doc.get("factors", {})
    core.check(core.ids(controls) <= factors.keys(), "Unknown control identifier")
    zero = (0,) * len(controls)
    symbols = {name: {zero[:i] + (1,) + zero[i + 1 :]: Q(1)} for i, name in enumerate(controls)}
    try:
        order = core.validate(doc, resolved=True)
    except RecursionError as exc:
        raise core.Unknown("Expression nesting too deep") from exc
    definitions = {
        v + "." + key: term
        for v in doc["maps"][doc["root"]]["in"]
        for key, term in doc["vectors"][v].get("v", {}).items()
    }
    for name in order:
        definitions.update(doc["maps"][name]["expr"])
    extra = {} if expressions is None else expressions
    core.check(
        isinstance(extra, dict) and not extra.keys() & (definitions.keys() | set(fields)),
        "Extra terms need distinct names",
    )
    remaining = _MAX_WORK

    @cache
    def field(name):
        if name not in definitions:
            raise core.Unknown("Missing expression for " + name)
        return term(definitions[name])

    def term(t):
        nonlocal remaining
        remaining -= 1
        _limit(remaining >= 0)
        if isinstance(t, str) and t != "*":
            if not t.startswith("@"):
                return field(t)
            key = t[1:]
            if key in symbols:
                return symbols[key]
            if key not in factors:
                raise core.Unknown("Unknown factor " + t)
            t = _rational(factors[key]["value"])
        if not isinstance(t, list):
            c = _rational(t)
            return {zero: c} if c else {}

        core.check(t and isinstance(t[0], str), "Expected an expression")
        op = t[0]
        if op not in ("+", "-", "*", "/", "neg", "scale"):
            raise core.Unknown("Unsupported polynomial operation: " + op)
        core.check(len(t) == {"neg": 2, "scale": 5}.get(op, 3), "Invalid polynomial expression")
        if op == "scale":
            return _scaled(term(t[4]), _rational(t[1]))
        if op == "neg":
            return _scaled(term(t[1]), -1)
        a, b = term(t[1]), term(t[2])
        remaining -= len(a) * len(b) if op == "*" else len(a) + len(b)
        _limit(remaining >= 0)
        if op == "/":
            if set(b) != {zero}:
                raise core.Unknown("Division needs a nonzero constant denominator")
            return _scaled(a, 1 / b[zero])
        if op == "*":
            return _collect(
                (tuple(x + y for x, y in zip(i, j)), u * v)
                for i, u in a.items()
                for j, v in b.items()
            )
        right = b.items() if op == "+" else ((i, -c) for i, c in b.items())
        return _collect(chain(a.items(), right))

    try:
        result = {name: field(name).copy() for name in fields}
        result.update((name, term(t).copy()) for name, t in extra.items())
        return result
    except RecursionError as exc:
        raise core.Unknown("Polynomial dependency chain too deep") from exc


def _items(poly, width):
    _limit(width <= _MAX_AXES and len(poly) <= _MAX_TERMS)
    for powers, c in poly.items():
        core.check(
            len(powers) == width and all(type(k) is int and k >= 0 for k in powers),
            "Invalid monomial dimension or exponent",
        )
        _limit(sum(powers) <= _MAX_DEGREE)
        coefficient = _rational(c)
        if coefficient:
            yield powers, coefficient


def value(poly: Poly, point: tuple[Q, ...]) -> Q:
    """Evaluate one rational point, including a zero-dimensional constant."""
    coords = tuple(map(_rational, point))
    total = Q(0)
    for powers, c in _items(poly, len(coords)):
        for x, k in zip(coords, powers):
            if k:
                c = _rational(c * x**k)
        total = _rational(total + c)
    return total


def derivative(poly: Poly, axis: int) -> Poly:
    """Differentiate, preserving the original control order and dimension."""
    core.check(type(axis) is int and axis >= 0, "Invalid derivative axis")
    width = len(next(iter(poly))) if poly else axis + 1
    core.check(axis < width, "Invalid derivative axis")
    return {
        k[:axis] + (k[axis] - 1,) + k[axis + 1 :]: _rational(c * k[axis])
        for k, c in _items(poly, width)
        if k[axis]
    }


def _weight(a, b, degree, k, i):
    """Bernstein coefficient i of x**k on [a, b], elevated to degree d.

    Pick k factors from i copies of b and d-i copies of a. Averaging the
    products gives the degree-d coefficients of ((1-t)*a + t*b)**k.
    """
    return _rational(
        sum(
            comb(i, j) * comb(degree - i, k - j) * b**j * a ** (k - j)
            for j in range(max(0, k + i - degree), min(i, k) + 1)
        )
        / Q(comb(degree, k))
    )


def bounds(poly: Poly, box: tuple[tuple[Q, Q], ...]) -> tuple[Q, Q, bool]:
    """Enclose a polynomial over the whole box. True proves both extrema attained."""
    intervals = tuple((_rational(a), _rational(b)) for a, b in box)
    core.check(all(a <= b for a, b in intervals), "Reversed interval")
    # Substitute fixed coordinates first. They can lower the degree or cancel terms.
    fixed = {i: a for i, (a, b) in enumerate(intervals) if a == b}

    def reduced():
        for powers, c in _items(poly, len(intervals)):
            k = list(powers)
            for axis, x in fixed.items():
                if k[axis]:
                    c = _rational(c * x ** k[axis])
                    k[axis] = 0
            yield tuple(k), c

    p = _collect(reduced())
    if not p:
        return Q(0), Q(0), True
    degrees = tuple(map(max, zip(*p)))
    active = [i for i, d in enumerate(degrees) if d]
    if not active:
        c = next(iter(p.values()))
        return c, c, True
    # Avoid an exponential tensor grid for affine channels with many controls.
    if all(sum(k) <= 1 for k in p):
        lo = hi = p.get((0,) * len(intervals), Q(0))
        for k, c in p.items():
            if 1 in k:
                a, b = intervals[k.index(1)]
                lo = _rational(lo + c * (a if c > 0 else b))
                hi = _rational(hi + c * (b if c > 0 else a))
        return lo, hi, True
    if len(active) == 1 and degrees[active[0]] == 2:
        axis = active[0]
        a, b = intervals[axis]
        coef = {k[axis]: c for k, c in p.items()}
        turning = -coef.get(1, 0) / (2 * coef[2])
        points = [a, b] + ([turning] if a < turning < b else [])
        vals = [_rational(coef.get(0, 0) + x * (coef.get(1, 0) + x * coef[2])) for x in points]
        return min(vals), max(vals), True

    size = prod(d + 1 for d in degrees)
    _limit(size <= _MAX_GRID and size * len(p) <= _MAX_WORK)

    @cache
    def weight(axis, k, i):
        return _weight(*intervals[axis], degrees[axis], k, i)

    # The tensor Bernstein basis is nonnegative and sums to one. Its coefficient
    # hull is therefore safe, and coefficients at box corners are actual values.
    coeffs, corners = [], []
    for index in product(*(range(d + 1) for d in degrees)):
        total = Q(0)
        for powers, c in p.items():
            for j in active:
                if powers[j]:
                    c = _rational(c * weight(j, powers[j], index[j]))
            total = _rational(total + c)
        coeffs.append(total)
        if all(index[j] in (0, degrees[j]) for j in active):
            corners.append(total)
    lo, hi = min(coeffs), max(coeffs)
    return lo, hi, lo == min(corners) and hi == max(corners)
