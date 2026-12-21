"""Find the first attainable component count and enclose its best axial span.

Words are generated from the primitive library, without positions or sockets.
Each exclusion applies to a continuous region. Budget exhaustion is inconclusive.
"""

from collections import deque
from dataclasses import dataclass
from fractions import Fraction as Q
from itertools import count, product
from math import ceil

from hksop.engine import policy as strategy
from hksop.engine.alignment import Part, invariant, overlap, parse, score, span_bound
from hksop.engine.pipeline import compile_case
from hksop.engine.point import evaluate
from hksop.language import core

FIELDS = ("dx", "da", "dh", "db")


@dataclass
class Budget:
    limit: int
    spent: int = 0

    def step(self, n):
        # Charge for increasing word length too. There is no component-count input.
        price = 1 + (n * n) // 64
        if self.spent + price > self.limit:
            raise core.Unknown("Search budget exhausted")
        self.spent += price


def _dominates(a, b):
    return all(
        v >= w
        for pair, other in zip(a.axes, b.axes, strict=True)
        for v, w in zip(pair, other, strict=True)
    )


def _reduce(parts):
    """Same size and objective. Drop a type only when another can copy every action."""
    frontier = []
    for p in parts:
        if not any(_dominates(q, p) for q in frontier):
            frontier = [q for q in frontier if not _dominates(p, q)] + [p]
    return frontier


def _bounds(s, lo, hi, cap):
    """Propagate z[i+1] >= z[i]+gap and z[last]-z[first] <= cap."""
    a, b = list(lo), list(hi)
    for _ in range(2):
        for i in range(1, len(a)):
            a[i] = max(a[i], a[i - 1] + s.gap)
            b[-i - 1] = min(b[-i - 1], b[-i] - s.gap)
        a[0] = max(a[0], a[-1] - cap)
        b[-1] = min(b[-1], b[0] + cap)
    if all(x <= y for x, y in zip(a, b, strict=True)):
        return tuple(a), tuple(b)
    return None


def _positions(s, lo, hi, cap):
    """Trial witnesses only. A failed point never eliminates a region."""
    n = len(lo)
    if n > 1:
        right = tuple(min(b, lo[0] + cap - (n - i - 1) * s.gap) for i, b in enumerate(hi))
        for i in range(n // 2, n):
            yield lo[:i] + right[i:]
        for i in range(1, n // 2):
            yield lo[:i] + right[i:]
        yield tuple(lo[0] + i * (right[-1] - lo[0]) / (n - 1) for i in range(n))
    yield lo
    yield hi
    yield tuple((a + b) / 2 for a, b in zip(lo, hi, strict=True))


@dataclass(frozen=True)
class Candidate:
    word: tuple
    positions: tuple
    cost: Q
    policy: tuple

    @property
    def span(self):
        return self.positions[-1] - self.positions[0] if self.positions else Q(0)


def _candidate(s, word, positions, budget):
    budget.step(len(word))
    cost, policy = score(s, word, positions, positions)
    return Candidate(word, positions, cost, policy) if s.meets(cost) else None


def _search(s, parts, n, cap, budget, hint=None):
    """Exhaust all words and cells, or find one witness, or raise Unknown."""
    initial = _bounds(s, (s.near,) * n, (s.far,) * n, cap)
    if initial is None:
        return None
    queue = deque()
    uncertain = False

    def consider(word, lo, hi, root):
        nonlocal uncertain
        budget.step(n)
        lower, policy = score(s, word, lo, hi)
        if s.ruled_out(lower):
            return None
        if lo == hi:
            if s.meets(lower):
                return Candidate(word, lo, lower, policy)
            uncertain = True
            return None
        if root:
            probes = []
            if hint is not None and hint < cap:
                probes.extend(_positions(s, lo, hi, hint))
            probes.extend(_positions(s, lo, hi, cap))
        else:
            probes = [tuple((a + b) / 2 for a, b in zip(lo, hi, strict=True)), lo, hi]
        for z in dict.fromkeys(probes):
            if (
                z[-1] - z[0] > cap
                or any(y - x < s.gap for x, y in zip(z, z[1:]))
                or any(not a <= x <= b for a, x, b in zip(lo, z, hi, strict=True))
            ):
                continue
            result = _candidate(s, word, z, budget)
            if result:
                return result
        widths = [(hi[i] - lo[i]) * sum(a[1] for a in part.axes) for i, part in enumerate(word)]
        if max(widths) > 0:
            queue.append((word, lo, hi, widths.index(max(widths))))
        else:
            uncertain = True
        return None

    for word in product(parts, repeat=n):
        budget.step(n)
        if s.ruled_out(span_bound(s, word, cap)):
            continue
        found = consider(word, *initial, True)
        if found:
            return found
    while queue:
        word, lo, hi, j = queue.popleft()
        mid = (lo[j] + hi[j]) / 2
        for a, b in ((lo, hi[:j] + (mid,) + hi[j + 1 :]), (lo[:j] + (mid,) + lo[j + 1 :], hi)):
            cell = _bounds(s, a, b, cap)
            if cell is not None:
                found = consider(word, *cell, False)
                if found:
                    return found
    if uncertain:
        raise core.Unknown("Numerical enclosure overlaps the acceptance threshold")
    return None


def _lower(s, word, width, budget):
    """Bracket a necessary span over continuous placements, without a grid assumption."""
    n = len(word)
    minimum = (n - 1) * s.gap
    budget.step(n)
    if not s.ruled_out(span_bound(s, word, minimum)):
        return minimum, minimum
    a, b = 0, ceil((width - minimum) / s.tolerance)
    while b - a > 1:
        budget.step(n)
        mid = (a + b) // 2
        if s.ruled_out(span_bound(s, word, minimum + mid * s.tolerance)):
            a = mid
        else:
            b = mid
    return minimum + a * s.tolerance, min(width, minimum + b * s.tolerance)


def _optimize(s, parts, budget, history):
    cost, policy = score(s, (), (), ())
    if s.meets(cost):
        return Candidate((), (), cost, policy), Q(0), None
    if not s.ruled_out(cost):
        raise core.Unknown("Overlap threshold unresolved for direct propagation")
    history.append(dict(count=0, reason="direct propagation", cost_lower=s.lower_cost(cost)))
    if s.observation == "locked":
        return None, None, "For symmetric errors a fixed offset cannot improve the worst case"
    if not parts:
        return None, None, "Empty primitive library"
    envelope = Part(
        "envelope",
        "bound",
        tuple(tuple(max(p.axes[i][j] for p in parts) for j in range(2)) for i in range(2)),
    )
    limit = invariant(s, envelope)
    if s.ruled_out(limit):
        history.append(
            dict(count="all positive", reason="missing direction", cost_lower=s.lower_cost(limit))
        )
        return None, None, "Every allowed primitive leaves an uncorrectable component"
    width = s.far - s.near
    for n in count(1):
        if (n - 1) * s.gap > width:
            return None, None, "No additional component fits the declared corridor"
        budget.step(n)
        optimistic = (envelope,) * n
        bound = span_bound(s, optimistic, width)
        if s.ruled_out(bound):
            history.append(
                dict(
                    count=n,
                    reason="all positions ruled out by support bound",
                    cost_lower=s.lower_cost(bound),
                )
            )
            continue
        lower, hint = _lower(s, optimistic, width, budget)
        best = _search(s, parts, n, width, budget, hint)
        if not best:
            history.append(dict(count=n, reason="continuous cells and component words exhausted"))
            continue
        try:
            while best.span - lower > s.tolerance:
                mid = (lower + best.span) / 2
                smaller = _search(s, parts, n, mid, budget)
                if smaller:
                    best = smaller
                else:
                    lower = mid
        except core.Unknown as exc:
            # The minimum count was proved before optimizing this secondary objective.
            return best, lower, str(exc)
        return best, lower, None


def _native(s, candidate, initial, knobs):
    """Emit the chosen component instances as a regular, editable 0.7 graph."""
    vectors = {"Source": {"v": initial}}
    factors, maps = {}, {}
    current, z = "Source", Q(0)

    def drift(i, position, dst):
        nonlocal current, z
        vectors[dst] = {}
        maps["Drift" + i] = dict(
            op="bench_space",
            out=[dst],
            params=dict(fields=list(FIELDS), length=position - z),
            **{"in": [current]},
        )
        z, current = position, dst

    for idx, (part, pos) in enumerate(
        zip(candidate.word, candidate.positions, strict=True), start=1
    ):
        suffix = str(idx)
        drift(suffix, pos, "At" + suffix)
        dst = "After" + suffix
        vectors[dst] = {}
        stage = {"in": [current], "out": [dst]}
        names = _controls(part, idx)
        for name, _, limit, unit in names:
            factors[name] = dict(
                role="control",
                unit=unit,
                value=knobs[name],
                range=[-limit, limit],
                source=part.name,
            )
        if part.op == "bench_mirror":
            params = {"fields": list(FIELDS)}
            for name, field, _, _ in names:
                params["turn" if field == "da" else "tilt"] = ["@" + name]
            stage.update(op=part.op, params=params)
        else:
            expr = {dst + "." + k: current + "." + k for k in FIELDS}
            for name, field, _, _ in names:
                key = dst + "." + field
                expr[key] = ["+", expr[key], "@" + name]
            stage.update(op="expr", expr=expr)
        maps["Element" + suffix] = stage
        current = dst
    drift("End", s.length, "Receiver")
    maps["System"] = {"op": "group", "children": list(maps), "in": ["Source"], "out": ["Receiver"]}
    doc = dict(
        format=core.FORMAT,
        id="Alignment",
        mode="candidate",
        root="System",
        vectors=vectors,
        maps=maps,
        factors=factors,
        units={"dx": "um", "da": "urad", "dh": "um", "db": "urad"},
    )
    return {"document": doc, "models": ["bench@1"]}


def _controls(part, index):
    """The mirror graph accepts *mechanical* angles, the optimizer uses optical kicks."""
    half = 2 if part.op == "bench_mirror" else 1
    names = ("dx", "turn", "dh", "tilt") if half == 2 else FIELDS
    return [
        (name + str(index), field, limit / (half if i % 2 else 1), "urad" if i % 2 else "um")
        for i, (name, field, limit) in enumerate(
            zip(names, FIELDS, part.axes[0] + part.axes[1], strict=True)
        )
        if limit
    ]


def _trace(s, candidate, initial, knobs):
    witness = _native(s, candidate, initial, knobs)
    out = evaluate(compile_case(witness["document"], witness["models"]))
    if not out["inside_domain_and_windows"]:
        raise core.Unknown("Generated witness left its declared domain")
    state = out["outputs"]["Receiver"]
    cost = sum(
        (state[k] / scale) ** 2
        for k, scale in zip(FIELDS, (s.radius, s.divergence) * 2, strict=True)
    )
    if not s.meets(cost):
        raise core.Unknown("Native replay did not verify the overlap threshold")
    return cost, witness, state, out["aperture_state"]


def _replay(s, candidate):
    """Recompile each signed corner. Keep the complete worst-case graph and policy."""
    rows = []
    peak, request, aperture = Q(-1), None, None
    for (x, left), (y, right) in product(*(axis.items() for axis in candidate.policy)):
        initial = dict(zip(FIELDS, x + y, strict=True))
        knobs = {}
        for j, part in enumerate(candidate.word):
            response = dict(zip(FIELDS, left[j] + right[j], strict=True))
            for name, field, _, _ in _controls(part, j + 1):
                knobs[name] = response[field] / (2 if part.op == "bench_mirror" else 1)
        cost, witness, state, stop = _trace(s, candidate, initial, knobs)
        rows.append(dict(input=initial, controls=knobs, output=state))
        if cost > peak:
            peak, request, aperture = cost, witness, stop
    if peak != candidate.cost:
        raise core.Unknown("Policy and graph disagree")
    return dict(
        request=request,
        aperture_state=aperture,
        policy=rows,
        replayed_corners=len(rows),
        worst_overlap_approx=overlap(peak),
        cost_upper=peak,
        extension="Use common multilinear weights over the observed input box. "
        "Affine propagation and convex target extend the witness to all interior inputs.",
    )


def align(request):
    """Minimum component count first, then best end-to-end span within tolerance."""
    budget = Budget(request.get("budget", 1024))
    core.check(1 <= budget.limit <= 100000, "Search budget must be 1..100000")
    s, library = parse(request)
    box = {k: (-width, width) for k, width in zip(FIELDS, s.errors[0] + s.errors[1], strict=True)}
    if "values" in request:
        strategy.values(box, request["values"])
    parts = _reduce(library)
    history = []
    report = dict(
        scope="ideal unfolded paraxial ray, matched Gaussian waist in air, modal overlap only",
        objective=["component count", "first-to-last span (mm)"],
        observation=s.observation,
        threshold_cost_enclosure=list(s.threshold),
        dominated_by={
            p.name: next(q.name for q in parts if _dominates(q, p))
            for p in library
            if p not in parts
        },
        excluded=history,
        manufacturing_released=False,
    )
    try:
        best, lower, reason = _optimize(s, parts, budget, history)
        if best is None:
            return dict(report, state="fail", reason=reason, work=budget.spent)
        span = dict(
            lower_mm=lower,
            upper_mm=best.span,
            tolerance_mm=s.tolerance,
            state="pass" if best.span - lower <= s.tolerance else "unknown",
        )
        if reason:
            span["reason"] = reason
        replay = _replay(s, best)
        if "values" in request:
            point = request["values"]
            knobs = strategy.interpolate(box, point, replay["policy"], key="input")
            cost, doc, output, _ = _trace(s, best, point, knobs)
            replay["setting"] = dict(
                input=point,
                controls=knobs,
                output=output,
                overlap_approx=overlap(cost),
                request=doc,
            )
        return dict(
            report,
            state="pass",
            work=budget.spent,
            minimum_count=len(best.word),
            elements=[
                dict(instance="Element" + str(i), primitive=p.name, z_mm=z)
                for i, (p, z) in enumerate(zip(best.word, best.positions, strict=True), 1)
            ],
            span=span,
            **replay,
        )
    except core.Unknown as exc:
        return dict(report, state="unknown", reason=str(exc), work=budget.spent)
