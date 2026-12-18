"""Exact control reachability and locked acceptance for bounded affine graphs.

One shared factor table drives every output. Periodic equations subdivide
domains into convex pieces, never changing the mechanical factor coordinates.
"""

from dataclasses import dataclass
from fractions import Fraction
from math import ceil, floor

from hksop.engine.linear import feasible, project, rank
from hksop.language import core
from hksop.language.core import Unknown, check, number

LIMIT = 4096


def _add(a, b, sign=1):
    result = dict(a)
    for key, value in b.items():
        result[key] = result.get(key, 0) + sign * value
    return {k: v for k, v in result.items() if v}


def _scale(coeff, gain):
    return {k: gain * v for k, v in coeff.items() if gain and v}


def _term(expr, factors, fields):
    """Reduce one expression, retaining factor identity in the coefficients."""
    if expr is None or expr == "*":
        raise Unknown("Unspecified or unbound component")
    if isinstance(expr, str):
        if not expr.startswith("@"):
            return fields[expr]
        name = expr[1:]
        factor = factors[name]
        coeff = {"": number(factor["value"])} if factor["role"] == "fixed" else {name: Fraction(1)}
        return {"unit": factor["unit"], "coeff": coeff}
    if not isinstance(expr, list):
        return {"unit": None, "coeff": {"": number(expr)}}

    op = expr[0]
    if op in ("scale", "neg"):
        arg = _term(expr[-1], factors, fields)
        gain = number(expr[1]) if op == "scale" else -1
        unit = expr[3] if op == "scale" else arg["unit"]
        return {"unit": unit, "coeff": _scale(arg["coeff"], gain)}
    if op not in ("+", "-", "*", "/"):
        raise Unknown("No affine reduction for " + op)

    a, b = (_term(x, factors, fields) for x in expr[1:])
    x, y = a["coeff"], b["coeff"]
    unit = a["unit"] or b["unit"]
    if op in ("+", "-"):
        coeff = _add(x, y, 1 if op == "+" else -1)
    else:
        if op == "*" and y.keys() - {""}:
            x, y = y, x
        if y.keys() - {""}:
            raise Unknown("Product of variables or a variable denominator")
        scalar = y.get("", Fraction(0))
        check(op != "/" or scalar != 0, "Division by zero")
        coeff = _scale(x, scalar if op == "*" else 1 / scalar)
        if op == "*" and a["unit"] in (None, "1"):
            unit = b["unit"] or a["unit"]
        if op == "/" and a["unit"] and a["unit"] == b["unit"]:
            unit = "1"
    return {"unit": unit, "coeff": coeff}


def _frames(expr, vectors):
    if isinstance(expr, list):
        if expr[0] != "lit":
            for operand in expr[4:] if expr[0] == "scale" else expr[1:]:
                yield from _frames(operand, vectors)
    elif isinstance(expr, str) and "." in expr:
        frame = vectors[expr.split(".")[0]].get("frame")
        if frame:
            yield frame


def _require_supported(name, factor):
    role = factor["role"]
    if (
        role not in ("fixed", "control", "noise")
        or "choices" in factor
        or type(factor["value"]) not in (int, Fraction)
    ):
        raise Unknown("A bound continuous factor is required for " + name)
    if role != "fixed" and factor.get("range") is None:
        raise Unknown("Missing finite bounds for " + name)


def _factor_space(factors):
    """Fix all but continuous controls or noise at their declared values."""
    values, boxes = {}, {}
    controls, noise = [], []
    for name, factor in sorted(factors.items()):
        _require_supported(name, factor)
        role = factor["role"]
        values[name] = number(factor["value"])
        if role == "fixed":
            continue
        lo, hi = boxes[name] = tuple(map(number, factor["range"]))
        check(lo <= values[name] <= hi, "Factor value outside its bounds: " + name)
        if role == "noise":
            noise.append(name)
        elif lo < hi:
            controls.append(name)
    return controls, noise, values, boxes


def lower(document):
    """Convert a resolved graph to an independent rational coefficient table."""
    doc = core.literals(document)
    order = core.validate(doc, resolved=True)
    if "contract" in doc:
        raise Unknown("Coverage contracts require a strategy solver")
    factors, vectors = doc.get("factors", {}), doc["vectors"]
    for name, factor in factors.items():
        _require_supported(name, factor)
    units, periods = core.dimensions(doc.get("units", {}))
    root = doc["maps"][doc["root"]]
    outputs = {v: [] for v in root["out"]}
    fields = {}

    def put(ref, expr):
        vector, component = ref.split(".")
        value = _term(expr, factors, fields)
        check(value["unit"] in (None, units[component]), "Unit mismatch at " + ref)
        fields[ref] = dict(unit=units[component], coeff=value["coeff"])
        if component in periods:
            fields[ref]["period"] = periods[component]
        if vector in outputs:
            outputs[vector].append(ref)

    for name in root["in"]:
        for field, expr in vectors[name].get("v", {}).items():
            put(name + "." + field, expr)
    rules = list(doc.get("constraints", []))
    for node in order:
        mapping = doc["maps"][node]
        for ref, expr in mapping["expr"].items():
            put(ref, expr)
        for name in mapping["out"]:
            for field, value in vectors[name].get("v", {}).items():
                rules.append(
                    dict(use="accept", lhs=name + "." + field, cmp="==", rhs=value, source="v")
                )

    constraints = []
    for rule in rules:
        left, right = rule["lhs"], rule["rhs"]
        if len(set(_frames(left, vectors)) | set(_frames(right, vectors))) > 1:
            raise Unknown("Map both operands to the same coordinate frame before comparing")
        period = core.comparison(rule, periods, units, factors)
        entry = dict(rule, lhs=_term(left, factors, fields), rhs=_term(right, factors, fields))
        entry.pop("period", None)
        if period is not None:
            entry.update(cmp="periodic_eq", period=period)
        constraints.append(entry)
    return dict(fields=fields, factors=factors, outputs=outputs, constraints=constraints)


def merge(spans):
    """Sorted union of closed intervals, preserving every open gap."""
    combined = []
    for lo, hi in sorted(spans):
        if combined and lo <= combined[-1][1]:
            combined[-1][1] = max(combined[-1][1], hi)
        else:
            combined.append([lo, hi])
    return combined


def arcs(spans, period, *, signed=True):
    """Project onto a half-open circle, retaining its left endpoint at the cut."""
    p = number(period)
    check(p > 0, "A period must be positive")
    left = -p / 2 if signed else Fraction(0)
    right = left + p
    pieces = []
    for lo, hi in spans:
        if hi - lo >= p:
            pieces = [(left, right)]
            break
        start = (lo - left) % p + left
        end = start + (hi - lo)
        if end < right:
            pieces.append((start, end))
        else:
            pieces.extend([(start, right), (left, end - p)])
    return [dict(lo=lo, hi=hi, hi_closed=hi != right) for lo, hi in merge(pieces)]


def _extent(parts):
    return [parts[0][0], parts[-1][1]] if parts else None


def _offset(coeff, names, values):
    """Substitute the current values of all columns outside the free set."""
    return coeff.get("", 0) + sum(a * values[k] for k, a in coeff.items() if k and k not in names)


@dataclass(frozen=True)
class _Condition:
    use: str
    coeff: dict
    cmp: str
    tol: Fraction
    unit: str | None
    period: Fraction | None

    @classmethod
    def read(cls, rule):
        left, right = rule["lhs"], rule["rhs"]
        a, b = left.get("unit"), right.get("unit")
        check(not a or not b or a == b, "Constraint unit mismatch")
        use, cmp = rule["use"], rule["cmp"]
        check(use in ("domain", "window", "target", "accept"), "Unknown constraint use")
        check(cmp in ("==", ">=", "<=", "periodic_eq"), "Unknown comparison")
        period = number(rule["period"]) if cmp == "periodic_eq" else None
        check(period is None or period > 0, "A period must be positive")
        tol = number(rule.get("tol", 0))
        check(tol >= 0, "Tolerance cannot be negative")
        coeff = _add(left["coeff"], right["coeff"], -1)
        return cls(use, coeff, cmp, tol, a or b, period)

    def planes(self, names, values, shift=0):
        """Express a residual around shift in the coordinates of this domain."""
        row = tuple(self.coeff.get(name, 0) for name in names)
        constant = _offset(self.coeff, names, values) - shift
        if self.cmp != ">=":
            yield row, self.tol - constant
        if self.cmp != "<=":
            yield tuple(-v for v in row), self.tol + constant


class _Domain:
    """One convex piece with a feasible point and cached directional extrema."""

    def __init__(self, names, values, planes):
        self.names = names
        self.values = values
        self.planes = planes
        self.point = feasible(len(names), planes)
        self._projections = {}

    def restrict(self, rules, shift=0):
        extra = [plane for c in rules for plane in c.planes(self.names, self.values, shift)]
        return _Domain(self.names, self.values, self.planes + extra)

    def _project(self, row):
        if row not in self._projections:
            lo, hi = project(len(self.names), self.planes, row)
            self._projections[row] = lo, hi
            self._projections[tuple(-v for v in row)] = -hi, -lo
        return self._projections[row]

    def bounds(self, coeff):
        row = tuple(coeff.get(k, 0) for k in self.names)
        constant = _offset(coeff, self.names, self.values)
        lo, hi = self._project(row) if any(row) else (0, 0)
        return constant + lo, constant + hi

    def affine_normals(self):
        """Only planes tight everywhere can reduce continuous dimension."""
        normals = []
        seen = set()
        for row, rhs in self.planes:
            if not any(row) or row in seen:
                continue
            if sum(a * b for a, b in zip(row, self.point)) != rhs:
                continue
            seen.add(row)
            lo, hi = self._project(row)
            if lo == hi:
                normals.append(row)
                seen.add(tuple(-v for v in row))
        return normals


class _Problem:
    """Maintain the common working point and one budget for all branches."""

    def __init__(self, factors):
        self.controls, self.noise, self.values, self.boxes = _factor_space(factors)
        self.remaining = LIMIT

    def _spend(self, count):
        self.remaining -= count
        if self.remaining < 0:
            raise Unknown("Periodic search exceeded its branch budget")

    def domains(self, names, limits):
        planes = []
        for k in names:
            lo, hi = self.boxes[k]
            row = tuple(int(k == name) for name in names)
            planes.extend([(row, hi), (tuple(-v for v in row), -lo)])
        for rule in limits:
            if rule.period is None:
                planes.extend(rule.planes(names, self.values))
        domain = _Domain(names, self.values, planes)
        pieces = [domain] if domain.point is not None else []
        return self._periodic(pieces, limits)

    def _periodic(self, pieces, rules):
        for rule in rules:
            p = rule.period
            if p is None:
                continue
            if 2 * rule.tol >= p:
                self._spend(len(pieces))
                continue
            expanded = []
            for domain in pieces:
                lo, hi = domain.bounds(rule.coeff)
                first = ceil((lo - rule.tol) / p)
                last = floor((hi + rule.tol) / p)
                self._spend(max(0, last - first + 1))
                for k in range(first, last + 1):
                    piece = domain.restrict([rule], k * p)
                    if piece.point is not None:
                        expanded.append(piece)
            pieces = expanded
            if not pieces:
                break
        return pieces

    def witness(self, nominal, targets):
        # Restrict copies only after all ordinary goals have been imposed.
        plain = [rule for rule in targets if rule.period is None]
        pieces = nominal
        if plain:
            self._spend(len(plain) * len(pieces))
            narrowed = (domain.restrict(plain) for domain in pieces)
            pieces = [domain for domain in narrowed if domain.point is not None]
        pieces = self._periodic(pieces, targets)
        return dict(zip(self.controls, pieces[0].point)) if pieces else None


def _response(fields, outputs, problem, nominal):
    """Compute the algebraic ranks and dimensions on the same domain pieces."""
    rows = [name for group in outputs.values() for name in group]

    def matrix(names):
        return [[fields[row]["coeff"].get(k, 0) for k in names] for row in rows]

    J, E = matrix(problem.controls), matrix(problem.noise)
    raw_rank = rank(J)
    # A union of isolated points has dimension zero. Do not span across gaps.
    # A full-dimensional piece already realizes the unconstrained response.
    origins = set()
    unrestricted = False
    for domain in nominal:
        normals = tuple(domain.affine_normals()) if rows else ()
        if not normals:
            unrestricted = True
            break
        origins.add(normals)
    dimensions = (
        [] if unrestricted else [(list(base), rank(base), rank(list(base) + J)) for base in origins]
    )
    joint = (
        raw_rank
        if unrestricted
        else max((total - fixed for _, fixed, total in dimensions), default=None)
    )
    branches, restricted = {}, {}
    start = 0
    for key, group in outputs.items():
        stop = start + len(group)
        selected, held = J[start:stop], J[:start] + J[stop:]
        dimension = rank(selected)
        independent = raw_rank - rank(held)
        branches[key] = dict(rank=dimension, while_others_held=independent)
        if not unrestricted:
            dimension = max(
                (rank(base + selected) - fixed for base, fixed, _ in dimensions), default=None
            )
            independent = max(
                (total - rank(base + held) for base, _, total in dimensions), default=None
            )
        restricted[key] = dict(dimension=dimension, while_others_held=independent)
        start = stop
    return dict(
        rows=rows,
        controls=problem.controls,
        noise=problem.noise,
        J=J,
        E=E,
        rank=raw_rank,
        branches=branches,
        reachable_dimension=dict(joint=joint, branches=restricted),
    )


def _prediction(field, values, nominal, locked):
    coeff = field["coeff"]
    value = _offset(coeff, (), values)
    result = dict(unit=field["unit"], coeff=dict(coeff), value=value)
    period = field.get("period")
    if period is not None:
        check(number(period) > 0, "A period must be positive")
        result.update(period=period, wrapped_value=value % period)
    for name, pieces in (("reach", nominal), ("locked", locked)):
        spans = merge(piece.bounds(coeff) for piece in pieces)
        result[name] = _extent(spans)
        result[name + "_parts"] = spans
        if period is not None:
            result[name + "_arcs"] = arcs(spans, period, signed=False)
    return result


def _evidence(rules, values, locked):
    """Acceptance is universal over locked noise, independently of target search."""
    accepted, periodic = [], []
    for index, rule in enumerate(rules):
        if rule.use != "accept" and rule.period is None:
            continue
        spans = merge(piece.bounds(rule.coeff) for piece in locked)
        bounds = _extent(spans)
        item = dict(index=index, unit=rule.unit, lhs_minus_rhs=bounds, residual_parts=spans)
        state = "unknown"
        if rule.period is not None:
            current = _offset(rule.coeff, (), values)
            delta = core.signed_delta(current, 0, rule.period)
            folded = arcs(spans, rule.period)
            worst = max((max(abs(s["lo"]), abs(s["hi"])) for s in folded), default=None)
            item.update(
                period=rule.period,
                signed_residual=delta,
                distance=abs(delta),
                tolerance=rule.tol,
                locked_arcs=folded,
                worst_distance=worst,
            )
            periodic.append(dict(item, use=rule.use))
            if worst is not None:
                state = "pass" if worst <= rule.tol else "fail"
        elif bounds is not None:
            lo, hi = bounds
            valid = (rule.cmp == "<=" or lo >= -rule.tol) and (rule.cmp == ">=" or hi <= rule.tol)
            state = "pass" if valid else "fail"
        if rule.use == "accept":
            accepted.append(dict(item, state=state))
    return accepted, periodic


def solve(ir):
    """Solve one rational IR. No goal or acceptance test alters the prediction domain."""
    problem = _Problem(ir["factors"])
    rules = [_Condition.read(rule) for rule in ir["constraints"]]
    limits = [rule for rule in rules if rule.use in ("domain", "window")]
    targets = [rule for rule in rules if rule.use == "target"]

    nominal = problem.domains(problem.controls, limits)
    locked = problem.domains(problem.noise, limits)
    witness = problem.witness(nominal, targets) if targets else None
    accepted, periodic = _evidence(rules, problem.values, locked)
    fields = {
        k: _prediction(field, problem.values, nominal, locked) for k, field in ir["fields"].items()
    }
    response = _response(ir["fields"], ir["outputs"], problem, nominal)
    return dict(
        response,
        fields=fields,
        accept=accepted,
        periodic=periodic,
        conditional=any(rule.use == "window" for rule in limits),
        nominal_domain="pass" if nominal else "fail",
        locked_domain="pass" if locked else "fail",
        domains=dict(nominal_parts=len(nominal), locked_parts=len(locked)),
        targets=("pass" if witness is not None else "fail") if targets else "not_requested",
        witness=witness,
    )
