"""Exact linear algebra for closed half-spaces row · x ≤ rhs.

Fourier–Motzkin elimination retains a reconstruction trace for witnesses or
leaves one auxiliary coordinate for projection. All divisions are rational.
"""

from fractions import Fraction

from hksop.language.core import Unknown, number

_MAX_ROWS = 20_000
_MAX_PAIRS = 100_000


def _row(values, width):
    row = tuple(map(number, values))
    if len(row) != width:
        raise ValueError("Inconsistent row length")
    return row


def rank(rows):
    """Return the row rank, including zero for an empty matrix."""
    pivots = {}
    width = None
    for values in rows:
        if width is None:
            width = len(values)
        row = _row(values, width)
        for column in range(width):
            factor = row[column]
            if not factor:
                continue
            if column not in pivots:
                pivots[column] = tuple(x / factor for x in row)
                break
            row = tuple(x - factor * y for x, y in zip(row, pivots[column]))
    return len(pivots)


class _Infeasible(Exception):
    """Only a proven contradiction may be converted to an empty result."""


def _compact(planes):
    """Normalize by a positive factor and keep the tightest parallel bound."""
    bounds = {}
    for row, rhs in planes:
        scale = next((abs(v) for v in row if v), None)
        if scale is None:
            if rhs < 0:
                raise _Infeasible
            continue
        if scale != 1:
            row, rhs = tuple(v / scale for v in row), rhs / scale
        if row in bounds and bounds[row] <= rhs:
            continue
        opposite = tuple(-v for v in row)
        if opposite in bounds and bounds[opposite] < -rhs:
            raise _Infeasible
        bounds[row] = rhs
        if len(bounds) > _MAX_ROWS:
            raise Unknown("Linear elimination exceeded the retained row limit")
    return bounds


def _without(row, column):
    return row[:column] + row[column + 1 :]


def _eliminate(bounds, column):
    lower, upper = {}, {}
    for row, rhs in bounds.items():
        coefficient = row[column]
        rest = _without(row, column)
        if not coefficient:
            yield rest, rhs
            continue
        # The eliminated coordinate is bounded by rhs/a - (rest/a) · x.
        slope = tuple(v / coefficient for v in rest)
        side = upper if coefficient > 0 else lower
        side[slope] = rhs / coefficient

    # A matching pair is an equality. Substitution avoids a Cartesian product.
    pivot = next((r for r in lower if lower[r] == upper.get(r)), None)
    if pivot is None and len(lower) * len(upper) > _MAX_PAIRS:
        raise Unknown("Linear elimination exceeded the pair limit")
    for a, lo in lower.items():
        pairs = upper.items() if pivot is None or a == pivot else [(pivot, upper[pivot])]
        for b, hi in pairs:
            yield tuple(y - x for x, y in zip(a, b)), hi - lo


def _reduce(width, planes, objective=None):
    if type(width) is not int or width < 0:
        raise ValueError("Expected a nonnegative dimension")

    def initial():
        if objective is not None:
            # Last coordinate t is the value of the objective at x.
            row = _row(objective, width) + (Fraction(-1),)
            yield row, Fraction(0)
            yield tuple(-v for v in row), Fraction(0)
        extra = () if objective is None else (Fraction(0),)
        for row, rhs in planes:
            yield _row(row, width) + extra, number(rhs)

    bounds = _compact(initial())
    history = []
    for count in range(width, 0, -1):

        def cost(column):
            return sum(r[column] > 0 for r in bounds) * sum(r[column] < 0 for r in bounds)

        column = min(range(count), key=cost)
        if objective is None:
            history.append((column, bounds))
        bounds = _compact(_eliminate(bounds, column))
    return bounds, history


def _interval(bounds, column, point):
    lo = hi = None
    for row, rhs in bounds.items():
        if not row[column]:
            continue
        offset = sum(a * b for a, b in zip(_without(row, column), point))
        endpoint = (rhs - offset) / row[column]
        if row[column] > 0:
            hi = endpoint if hi is None else min(hi, endpoint)
        else:
            lo = endpoint if lo is None else max(lo, endpoint)
    if lo is not None and hi is not None and lo > hi:
        raise _Infeasible
    return lo, hi


def feasible(width, planes):
    """Return one feasible point or None. The zero-dimensional point is []."""
    try:
        _, history = _reduce(width, planes)
        point = []
        for column, bounds in reversed(history):
            lo, hi = _interval(bounds, column, point)
            value = Fraction(0)
            if lo is not None:
                value = max(value, lo)
            if hi is not None:
                value = min(value, hi)
            point.insert(column, value)
        return point
    except _Infeasible:
        return None


def project(width, planes, objective):
    """Return the exact closed interval of objective · x, or None if empty."""
    try:
        bounds, _ = _reduce(width, planes, objective)
        lo, hi = _interval(bounds, 0, ())
        if lo is None or hi is None:
            raise ValueError("Unbounded projection")
        return lo, hi
    except _Infeasible:
        return None
