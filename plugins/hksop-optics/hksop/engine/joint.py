"""Lift named fields into independent request coordinates on an affine graph.

Controls are chosen after seeing the request, before any hidden noise. A
single actuator assignment must meet all rows at once. Marginal projections
are informative but never sufficient for a joint coverage claim.
"""

from fractions import Fraction as Q
from itertools import product

from hksop.engine import linear, partition, pipeline, solver
from hksop.engine import policy as strategy
from hksop.language import core
from hksop.library import models


def _box(coeff, ranges):
    """Extrema of one linear form. Repeated factors have already been joined."""
    lo = hi = coeff.get("", 0)
    for name, (a, b) in ranges.items():
        gain = coeff.get(name, 0)
        lo += gain * (a if gain >= 0 else b)
        hi += gain * (b if gain >= 0 else a)
    return lo, hi


def _physical(compiled, fields, ranges):
    """Conservative validity over the whole domain, including hidden states."""
    for name, entry in compiled.get("meta", {}).get("resolution", {}).get("bindings", {}).items():
        if entry["op"] in models.OPS and (
            entry["op"] in ("bench_kit", "bench_aom_rf")
            or "aperture" in entry["params"]
            or compiled["maps"][name].get("hardware")
        ):
            raise core.Unknown("Joint coverage of bound hardware or stops is unverified")
    remaining = 4096
    for port, names in pipeline.optical_ports(compiled).items():
        parts = {k: fields[port + "." + k]["coeff"] for k in names}
        for key in ("power", "lambda", "qIm"):
            if key in parts:
                lo = _box(parts[key], ranges)[0]
                if lo < 0 or (lo == 0 and key != "power"):
                    raise core.Unknown(f"Physical domain needs restriction at {port}.{key}")
        if "s1" in names:
            stokes = [parts[k] for k in ("power", "s1", "s2", "s3")]
            varying = sorted({k for row in stokes for k in row if k})
            # The Stokes cone is convex. Test joint states, not independent bounds.
            vertices = [tuple(dict.fromkeys(ranges[k])) for k in varying]
            remaining -= 1 << sum(len(pair) == 2 for pair in vertices)
            if remaining < 0:
                raise core.Unknown("Physical validity corner limit")
            for values in product(*vertices):
                point = dict(zip(varying, values, strict=True))
                p, a, b, c = [
                    row.get("", 0) + sum(row.get(k, 0) * v for k, v in point.items())
                    for row in stokes
                ]
                if a * a + b * b + c * c > p * p:
                    raise core.Unknown("Stokes validity unverified at " + port)


def _conditions(rules, controls, noise, nominal):
    """Eliminate noise from each inequality by its exact support value."""
    planes = []
    for rule in rules:
        if rule["cmp"] == "periodic_eq" or "period" in rule:
            raise core.Unknown("A union of periodic branches need not be convex")
        if rule["use"] == "window" and noise:
            raise core.Unknown("Conditional noise windows need a separate coverage proof")
        left, right = rule["lhs"], rule["rhs"]
        a, b = left.get("unit"), right.get("unit")
        core.check(not a or not b or a == b, "Incompatible units")
        x, y = left["coeff"], right["coeff"]
        coeff = {k: x.get(k, 0) - y.get(k, 0) for k in x.keys() | y.keys()}
        lo, hi = _box(coeff, nominal if rule["use"] == "target" else noise)
        row = tuple(coeff.get(k, 0) for k in controls)
        tol = core.number(rule.get("tol", 0))
        if rule["cmp"] != ">=":
            planes.append((row, tol - hi))
        if rule["cmp"] != "<=":
            planes.append((tuple(-v for v in row), tol + lo))
    return planes


def _interval(value):
    core.check(isinstance(value, list) and len(value) == 2, "Expected [min,max] in field units")
    lo, hi = map(core.number, value)
    core.check(lo <= hi, "Reversed request")
    return [lo, hi]


def cover(compiled, requests, tolerances, budget=256, observation=None):
    """Prove a full box by convex interpolation or return a joint counterexample."""
    core.check(requests and tolerances.keys() <= requests.keys(), "Check request and tolerance IDs")
    core.check(1 <= budget <= 4096, "Corner budget must be 1..4096")
    wanted = {k: _interval(v) for k, v in sorted(requests.items())}
    tol = {k: core.number(tolerances.get(k, 0)) for k in wanted}
    core.check(min(tol.values()) >= 0, "Negative tolerance")
    if observation is not None:
        strategy.values(wanted, observation)
    tree = partition.project(compiled) if all(k.endswith(".power") for k in wanted) else None
    effective = tree.graph if tree else compiled
    table = solver.lower(effective)
    report = _affine(effective, table, wanted, tol, budget, observation)
    return partition.lift(tree, table, report) if tree else report


def _affine(compiled, table, wanted, tol, budget, observation):
    fields, factors = table["fields"], table["factors"]
    core.check(wanted.keys() <= fields.keys(), "Use known port.field names")
    if any("period" in fields[k] for k in wanted):
        raise core.Unknown("Periodic requests require a circular coverage proof")
    ranges = {
        k: tuple(map(core.number, v["range"]))
        for k, v in sorted(factors.items())
        if v["role"] != "fixed"
    }
    controls = [k for k in ranges if factors[k]["role"] == "control"]
    noise = {k: ranges[k] for k in ranges if factors[k]["role"] == "noise"}
    nominal = {k: (factors[k]["value"],) * 2 for k in noise}
    _physical(compiled, fields, ranges)
    n = len(controls)
    base = _conditions(table["constraints"], controls, noise, nominal)
    for i, name in enumerate(controls):
        a, b = ranges[name]
        row = tuple(int(j == i) for j in range(n))
        base += [(row, b), (tuple(-x for x in row), -a)]
    report = dict(
        scope="affine model and declared ranges only",
        quantifiers="forall request, exists common controls, forall noise",
        controls={k: ranges[k] for k in controls},
        noise=noise,
        requests=wanted,
        tolerances=tol,
        fields={},
        manufacturing_released=False,
    )
    if linear.feasible(n, base) is None:
        return dict(report, state="fail", reason="No setting satisfies the background constraints")

    forms = {}
    for ref in wanted:
        coeff = fields[ref]["coeff"]
        row = tuple(coeff.get(k, 0) for k in controls)
        lower, upper = linear.project(n, base, row)
        c = _box(coeff, nominal)[0]
        lo, hi = _box(coeff, noise)
        slack = tol[ref]
        # Guaranteed centers for a given u: [row.u + hi - slack, row.u + lo + slack].
        centers = [lower + hi - slack, upper + lo + slack] if hi - lo <= 2 * slack else []
        report["fields"][ref] = dict(
            unit=fields[ref]["unit"],
            offset=coeff.get("", 0),
            gains={k: coeff[k] for k in ranges if coeff.get(k, 0)},
            nominal_range=[lower + c, upper + c],
            guaranteed_centers=centers,
        )
        forms[ref] = (row, lo, hi)

    axes = [tuple(dict.fromkeys(v)) for v in wanted.values()]
    corners = 1 << sum(len(axis) > 1 for axis in axes)
    policy = []
    for vertex in product(*axes):
        if len(policy) == budget:
            return dict(
                report, state="unknown", reason="Corner budget", checked=budget, corners=corners
            )
        point = dict(zip(wanted, vertex, strict=True))
        planes = list(base)
        for ref, t in point.items():
            row, lo, hi = forms[ref]
            planes += [(row, t + tol[ref] - hi), (tuple(-v for v in row), lo - t + tol[ref])]
        values = linear.feasible(n, planes)
        if values is None:
            return dict(
                report, state="fail", counterexample=point, reason="Joint request infeasible"
            )
        locked = {}
        for ref, (row, lo, hi) in forms.items():
            offset = sum((a * u for a, u in zip(row, values, strict=True)), Q())
            locked[ref] = [offset + lo, offset + hi]
        policy.append(
            dict(request=point, controls=dict(zip(controls, values, strict=True)), locked=locked)
        )
    if observation is not None:
        controls_at_point = strategy.interpolate(wanted, observation, policy, key="request")
        report["setting"] = dict(request=observation, controls=controls_at_point)
    return dict(
        report,
        state="pass",
        corners=corners,
        policy=policy,
        extension="Interpolate all control values with the same multilinear corner weights.",
    )
