"""Continuous steering at a fixed, mode-matched Gaussian receiving plane.

The two transverse phase planes have independent, symmetric actuators. All
positions are in mm, offsets in um and slopes in urad in unfolded local axes.
The polygon computations and order bounds below use rational arithmetic.
"""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from itertools import product
from math import exp

from hksop.language import core

# The model's decimal pi is a truncation. Keep both sides for classification.
PI_LO = core.PI
PI_HI = core.PI + Q(1, 10**50)


@dataclass(frozen=True)
class Part:
    name: str
    op: str
    # For x and y, (position half range, optical deflection half range).
    axes: tuple[tuple[Q, Q], tuple[Q, Q]]


def _threshold(eta):
    """Enclose -ln(eta). Decimal.ln is correctly rounded to nearest."""
    if eta == 1:
        return Q(0), Q(0)
    with localcontext() as ctx:
        ctx.prec = 55
        value = Decimal(eta.numerator) / Decimal(eta.denominator)
        # Widen the division before using monotonicity, then widen the log.
        lower = -value.next_plus().ln().next_plus()
        upper = -value.next_minus().ln().next_minus()
        return max(Q(0), Q(lower)), Q(upper)


@dataclass(frozen=True)
class Mode:
    length: Q
    near: Q
    far: Q
    gap: Q
    tolerance: Q
    radius: Q
    divergence: Q
    errors: tuple[tuple[Q, Q], tuple[Q, Q]]
    threshold: tuple[Q, Q]
    observation: str

    def drift(self, z):
        return (self.length - z) / 1000

    def lower_cost(self, lower_bound):
        # The cost below uses pi_hi. Scaling both squared terms down by
        # (pi_lo/pi_hi)^2 gives a conservative lower bound for the real cost.
        return lower_bound * (PI_LO / PI_HI) ** 2

    def ruled_out(self, lower_bound):
        return self.lower_cost(lower_bound) > self.threshold[1]

    def meets(self, upper_bound):
        return upper_bound <= self.threshold[0]

    def corners(self, axis):
        return product(*(sorted({-x, x}) for x in self.errors[axis]))


def parse(request):
    """Do not supply placements, slots, guessed lengths or extra actuators."""
    item = request["alignment"]
    core.keys(
        item,
        "length_mm clearance_mm min_gap_mm waist_um wavelength_nm min_overlap "
        "input_half_widths observation",
        "span_tolerance_mm",
    )
    values = item["input_half_widths"]
    core.keys(values, "dx dh da db")
    errors = tuple(
        tuple(core.number(values[k]) for k in pair) for pair in (("dx", "da"), ("dh", "db"))
    )
    core.check(all(min(pair) >= 0 for pair in errors), "Negative input half width")
    length, clear, gap, waist, wave, eta = [
        core.number(item[k])
        for k in (
            "length_mm",
            "clearance_mm",
            "min_gap_mm",
            "waist_um",
            "wavelength_nm",
            "min_overlap",
        )
    ]
    core.check(length > 0 and 0 <= 2 * clear <= length and gap >= 0, "Invalid corridor")
    core.check(waist > 0 and wave > 0 and 0 < eta <= 1, "Invalid waist, wavelength or overlap")
    tol = core.number(item.get("span_tolerance_mm", Q(1, 100)))
    core.check(tol > 0, "Span tolerance must be positive")
    obs = item["observation"]
    core.check(obs in ("before_setting", "locked"), "Choose before_setting or locked")
    system = Mode(
        length,
        clear,
        length - clear,
        gap,
        tol,
        waist,
        1000 * wave / (PI_HI * waist),
        errors,
        _threshold(eta),
        obs,
    )

    names, parts = set(), []
    for record in request["primitives"]:
        core.check("id" in record and "op" in record, "Every primitive needs id and op")
        name, op = core.ident(record["id"]), core.ident(record["op"])
        core.check(name not in names, "Duplicate primitive")
        names.add(name)
        if op == "bench_mirror":
            core.keys(record, "id op turn_urad tilt_urad")
            axes = tuple((Q(0), 2 * core.number(record[k])) for k in ("turn_urad", "tilt_urad"))
        elif op == "local_offset":
            core.keys(record, "id op dx_um dh_um da_urad db_urad")
            axes = tuple(
                (core.number(record[x]), core.number(record[a]))
                for x, a in (("dx_um", "da_urad"), ("dh_um", "db_urad"))
            )
        else:
            raise core.Unknown(f"No alignment model for {op}. Cannot exclude this primitive.")
        core.check(
            all(min(pair) >= 0 for pair in axes) and any(max(pair) > 0 for pair in axes),
            "Each primitive needs nonnegative independent travels and at least one axis",
        )
        parts.append(Part(name, op, axes))
    return system, parts


def overlap(cost):
    """Display only. Decisions use meets and ruled_out, never a rounded eta."""
    return exp(-float(cost)) if cost < 1000 else 0.0


def _cross(p, q):
    return p[0] * q[1] - p[1] * q[0]


def _closest(columns, target):
    """Closest point to target in sum_i [-g_i,+g_i] and its box witness.

    Nonzero columns already occur in polar-angle order between 0 and pi/2.
    Start at all minus, flip to plus in order, then flip back. This traces
    the two boundary chains, also for a segment. Origin-edge triangles give
    witnesses for interior points without enumerating box corners.
    """
    n = len(columns)
    zero = (Q(0),) * n
    best = target[0] ** 2 + target[1] ** 2
    if not n or not best:
        return best, zero
    point = tuple(-sum(v[k] for v in columns) for k in range(2))
    recipe = None
    for step in range(2 * n):
        j = step % n
        sign = 1 if step < n else -1
        edge = tuple(2 * sign * v for v in columns[j])
        end = (point[0] + edge[0], point[1] + edge[1])
        area = _cross(point, end)
        if area > 0:
            a, b = _cross(target, end), _cross(point, target)
            if a >= 0 and b >= 0 and a + b <= area:
                best, recipe = Q(0), (sign, j, a / area, b / area)
                break
        along = sum((t - v) * d for t, v, d in zip(target, point, edge, strict=True))
        r = max(Q(0), min(Q(1), along / (edge[0] ** 2 + edge[1] ** 2)))
        dist = sum((t - v - r * d) ** 2 for t, v, d in zip(target, point, edge, strict=True))
        if dist < best:
            best, recipe = dist, (sign, j, 1 - r, r)
        point = end
    if not recipe:
        return best, zero
    sign, j, a, b = recipe
    # Interpolate the two signed box vertices. The remaining weight is at zero.
    return best, tuple(
        sign * ((a + b) if i < j else (b - a) if i == j else -(a + b)) for i in range(n)
    )


def _axis(system, word, lo, hi, axis):
    """Over one position cell, relax each steering generator independently.

    The convex hull of +/- U*(d,1) over d in [a,b] equals a centered
    parallelogram with generators U*((a+b)/2,1) and U*((b-a)/2,0).
    For a singleton cell the hull is exact.
    """
    limits = [part.axes[axis] for part in word]
    shift = sum((x for x, _ in limits), Q())
    columns = []
    indices = []
    for i, (_, u) in enumerate(limits):
        if u:
            a, b = system.drift(hi[i]), system.drift(lo[i])
            shift += u * (b - a) / 2
            columns.append((u * (a + b) / (2 * system.radius), u / system.divergence))
            indices.append(i)
    if shift:
        columns.insert(0, (shift / system.radius, Q(0)))
    costs, actions = [], {}
    for x, slope in system.corners(axis):
        target = (-(x + system.drift(0) * slope) / system.radius, -slope / system.divergence)
        cost, coeffs = _closest(columns, target)
        costs.append(cost)
        if lo == hi:
            kick = dict(zip(indices, coeffs[int(bool(shift)) :], strict=True))
            actions[x, slope] = tuple(
                (h * coeffs[0] if h else Q(0), u * kick.get(i, 0))
                for i, (h, u) in enumerate(limits)
            )
    return max(costs), actions


def score(system, word, lo, hi):
    """Worst optimal cost. Each measured input may use its own joint setting."""
    x, first = _axis(system, word, lo, hi, 0)
    y, second = _axis(system, word, lo, hi, 1)
    return x + y, (first, second)


def span_bound(system, word, span):
    """Lower bound for every placement with total span <= span.

    Test the linear functional x_out - d(z_j) * slope_out at each pivot.
    Its own angular control drops out. At the last pivot the numerator is
    bounded below by an affine function of the actual span. Dividing by a
    positive convex norm has its nonnegative minimum at an endpoint.
    """
    n = len(word)
    gap, start = system.gap, system.near
    total = Q(0)
    for axis, (x, slope) in enumerate(system.errors):
        shifts = sum(p.axes[axis][0] for p in word)
        angles = [p.axes[axis][1] for p in word]
        da = max(0, slope - sum(angles))
        dx = max(
            0,
            x
            + system.drift(0) * slope
            - shifts
            - sum(u * system.drift(start + i * gap) for i, u in enumerate(angles)),
        )
        bound = (dx / system.radius) ** 2 + (da / system.divergence) ** 2

        def residual(z, leverage):
            d = max(0, x + z * slope / 1000 - shifts - leverage / 1000)
            return d * d / (system.radius**2 + (system.drift(z) * system.divergence) ** 2)

        for j in range(n - 1):
            leverage = sum(
                u * (span - (n - 1 - abs(i - j)) * gap) for i, u in enumerate(angles) if i != j
            )
            bound = max(bound, residual(start + j * gap, leverage))
        # Ignore passive axes when locating the first and last kicks.
        # The unused ends of a word still consume space on the common rail.
        active = [i for i, u in enumerate(angles) if u]
        if active:
            a, b = active[0], active[-1]
            min_span = (b - a) * gap
            max_span = span - (n - 1 - (b - a)) * gap if a != b else Q(0)
            last = min(
                residual(
                    start + a * gap + t, sum((t - (i - a) * gap) * angles[i] for i in active[:-1])
                )
                for t in (min_span, max_span)
            )
            bound = max(bound, last)
        total += bound
    return total


def invariant(system, envelope):
    """A component count cannot create a missing actuator direction."""
    cost = Q(0)
    for (x, slope), (shift, turn) in zip(system.errors, envelope.axes, strict=True):
        if not turn:
            cost += (slope / system.divergence) ** 2
            if not shift:
                cost += ((x + system.drift(0) * slope) / system.radius) ** 2
        elif not shift and system.near == system.far:
            z = system.near
            cost += (x + z * slope / 1000) ** 2 / (
                system.radius**2 + (system.drift(z) * system.divergence) ** 2
            )
    return cost
