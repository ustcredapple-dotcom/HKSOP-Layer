"""Joint control and disturbance diagnostics for compiled HKSOP 0.7 graphs.

Use exact arithmetic wherever the periodic affine solver applies. Else, only
differentiate at the evaluated point. Never identify a local rank with coverage.
"""

import math
from fractions import Fraction as Q
from itertools import product

from hksop.engine import pipeline, solver
from hksop.engine.point import evaluate
from hksop.language import core
from hksop.library import aperture


def _residual(rule):
    result = dict(rule["lhs"]["coeff"])
    for k, value in rule["rhs"]["coeff"].items():
        result[k] = result.get(k, 0) - value
    return result


def _box(coeff, noise, factors):
    """The two corners that attain the residual extrema share one value per ID."""
    low, high = {}, {}
    for k in noise:
        a, b = factors[k]["range"]
        low[k], high[k] = (b, a) if coeff.get(k, 0) < 0 else (a, b)
    return low, high


def _offset(coeff, point, fs):
    return sum((coeff.get(k, 0) * (v - fs[k]["value"]) for k, v in point.items()), Q(0))


def _locked_issue(result, factors, ports):
    """Certify each affine bench state over the noise domain, including hidden ports."""
    if result["locked_domain"] != "pass":
        return None
    budget = 4096
    for port, names in ports.items():
        fields = {k: result["fields"][port + "." + k] for k in names}
        for k in ("power", "lambda", "qIm"):
            if k in fields:
                lo = fields[k]["locked"][0]
                if lo < 0 or (lo == 0 and k != "power"):
                    return f"{port}.{k} leaves its physical range under noise"
        if "s1" not in fields:
            continue

        # A component-wise enclosure is sufficient if it lies inside the cone.
        stokes = [fields[k] for k in ("power", "s1", "s2", "s3")]
        if sum(max(map(abs, f["locked"])) ** 2 for f in stokes[1:]) <= stokes[0]["locked"][0] ** 2:
            continue
        # Affine images of a box are convex hulls of the corner states. Use
        # the same noise ID in every component, including the total power.
        # The full box may overapproximate a window. Failure to prove physical
        # validity there is inconclusive, never a certificate of infeasibility.
        active = [
            k
            for k in result["noise"]
            if any(f["coeff"].get(k) for f in stokes)
            and factors[k]["range"][0] != factors[k]["range"][1]
        ]
        if (1 << len(active)) > budget:
            return f"Noise corner budget exceeded at {port}"
        budget -= 1 << len(active)
        for corner in product(*(factors[k]["range"] for k in active)):
            point = dict(zip(active, corner))
            power, a, b, c = [f["value"] + _offset(f["coeff"], point, factors) for f in stokes]
            if power < 0 or a * a + b * b + c * c > power * power:
                return f"Cannot certify physical Stokes states at {port} over the noise domain"
    return None


def _aperture_issue(result, factors, compiled, point, *, span="locked"):
    """Bound each illuminated stop from its incident field intervals."""
    variables = result["noise" if span == "locked" else "controls"]
    for name, visit in point["apertures"].items():
        if visit["state"] == "fail":
            return f"Projected aperture violated at {name}"
        if visit["state"] != "pass" or not variables:
            # No engineering claim is made for a graph without a known stop.
            continue
        params = compiled["meta"]["resolution"]["bindings"][name]["params"]
        prefix = visit["port"] + "."
        fields = result["fields"]
        radius = visit["radius_mm"]
        if visit["radius_source"] == "q":
            # w² scales as lambda * (y + x²/y). At positive y the maximum
            # over the enclosing box is attained at an endpoint of y.
            x = max(map(abs, fields[prefix + "qRe"][span]))
            wave = fields[prefix + "lambda"][span][1]
            for y in fields[prefix + "qIm"][span]:
                radius = max(radius, aperture.radius_mm({"qRe": x, "qIm": y, "lambda": wave}))

        delta = []
        for axis, center in zip(("dx", "dh"), params.get("center_um", [0, 0]), strict=True):
            field = fields.get(prefix + axis)
            if isinstance(center, str):
                # The same disturbance can translate both the beam and the stop.
                key = center[1:]
                coeff = field["coeff"].copy()
                coeff[key] = coeff.get(key, 0) - 1
                value = field["value"] - factors[key]["value"]
                corners = _box(coeff, variables, factors)
                delta.append(max(abs(value + _offset(coeff, c, factors)) for c in corners))
            else:
                bounds = field[span] if field else (0, 0)
                delta.append(max(abs(v - center) for v in bounds))
        offset = math.hypot(*delta) / 1000 + float(params.get("aperture", {}).get("offset_mm", 0))
        test = aperture.check(
            radius, visit["clear_mm"], visit["incidence_deg"], offset, visit["max_loss"]
        )
        if test["state"] != "pass":
            # Independent component bounds can lose correlations. Inconclusive
            # bounds do not prove that a physically attainable state clips.
            return f"Cannot certify projected aperture at {name} over the {span} domain"
    return None


def _guard_locked(result, factors, ports, compiled, point):
    issue = _locked_issue(result, factors, ports)
    if not issue and point and result["locked_domain"] == "pass":
        try:
            issue = _aperture_issue(result, factors, compiled, point)
        except (ValueError, ArithmeticError, core.Unknown) as exc:
            issue = "Unverified aperture over the noise domain: " + str(exc)
    if issue:
        result.update(locked_domain="unknown", physical_issue=issue)
        for check in result["accept"]:
            check["state"] = "unknown"


def _checked(ir, compiled, ports, point):
    result = solver.solve(ir)
    _guard_locked(result, ir["factors"], ports, compiled, point)
    if ports and result["witness"] is not None:
        # A mathematical solution may demand an impossible source state.
        fs = {
            k: dict(f, value=result["witness"].get(k, f["value"])) for k, f in ir["factors"].items()
        }
        try:
            candidate = evaluate(dict(compiled, factors=fs))
            for name, visit in candidate["apertures"].items():
                if visit["state"] == "fail":
                    raise core.Unknown(f"Projected aperture violated at {name}")
        except (ValueError, ArithmeticError, core.Unknown) as exc:
            result.update(
                targets="unknown", witness=None, physical_issue="Invalid witness: " + str(exc)
            )
    if (
        point
        and not point["inside_domain_and_windows"]
        and result["witness"] is None
        and result["nominal_domain"] == "pass"
    ):
        # Without a feasible current point or a checked target, the affine
        # control domain may only contain settings that clip the beam.
        try:
            issue = _aperture_issue(result, ir["factors"], compiled, point, span="reach")
        except (ValueError, ArithmeticError, core.Unknown) as exc:
            issue = "Unverified aperture over the control domain: " + str(exc)
        if issue:
            result["nominal_domain"] = "unknown" if result["controls"] else "fail"
            result.setdefault("physical_issue", issue)
    return result


def solve_checked(compiled):
    """Return exact solver evidence with model-specific physical validation."""
    pipeline.validate_observations(compiled)
    ports = pipeline.optical_ports(compiled)
    point = evaluate(compiled) if ports else None
    return _checked(solver.lower(compiled), compiled, ports, point)


def _robust_rules(ir, noise):
    """Eliminate the independent noise box analytically before choosing controls."""
    rules = []
    for c in ir["constraints"]:
        if c["use"] != "accept":
            rules.append(c)
            continue
        coeff = _residual(c)
        fs = ir["factors"]
        lo, hi = (_offset(coeff, corner, fs) for corner in _box(coeff, noise, fs))
        tol, cmp = Q(c.get("tol", 0)), c["cmp"]
        if cmp == "periodic_eq" and 2 * tol >= c["period"]:
            continue
        if cmp in ("==", "periodic_eq"):
            # A connected residual interval must fit inside one allowed band.
            tol -= (hi - lo) / 2
            if tol < 0:
                return None
            shift = (hi + lo) / 2
        else:
            shift = hi if cmp == "<=" else lo
        lhs = dict(c["lhs"]["coeff"])
        lhs[""] = lhs.get("", 0) + shift
        rules.append(dict(c, use="target", tol=tol, lhs=dict(c["lhs"], coeff=lhs)))
    if not any(c["use"] == "target" for c in rules):
        zero = {"unit": "1", "coeff": {}}
        rules.append(dict(use="target", cmp="==", lhs=zero, rhs=zero))
    return rules


def _recheck(ir, witness, compiled, ports):
    if witness is None:
        return None
    fs = {k: dict(f, value=witness.get(k, f["value"])) for k, f in ir["factors"].items()}
    point = None
    if ports:
        try:
            point = evaluate(dict(compiled, factors=fs))
            for name, visit in point["apertures"].items():
                if visit["state"] == "fail":
                    raise core.Unknown(f"Projected aperture violated at {name}")
        except (ValueError, ArithmeticError, core.Unknown) as exc:
            return dict(nominal=False, locked_domain="unknown", accept=[], physical_issue=str(exc))
    r = solver.solve(dict(ir, factors=fs))
    _guard_locked(r, fs, ports, compiled, point)
    # Re-solving a target would be existential. Test it with the controls fixed.
    values = {k: f["value"] for k, f in fs.items()}
    values[""] = 1
    nominal = True
    for c in ir["constraints"]:
        if c["use"] == "accept":
            continue
        gap = sum(a * values[k] for k, a in _residual(c).items())
        if c["cmp"] == "periodic_eq":
            gap = core.signed_delta(gap, 0, c["period"])
        tol = c.get("tol", 0)
        nominal &= (c["cmp"] == "<=" or gap >= -tol) and (c["cmp"] == ">=" or gap <= tol)
    check = dict(
        nominal=bool(nominal),
        locked_domain=r["locked_domain"],
        conditional=r["conditional"],
        accept=r["accept"],
    )
    if "physical_issue" in r:
        check["physical_issue"] = r["physical_issue"]
    return check


def _violation(ir, noise, settings, checks):
    """Construct a violating assignment. For periodic bands include interior cuts."""
    fs = ir["factors"]
    values = {"": 1, **{k: f["value"] for k, f in fs.items()}, **settings}
    for tested in checks:
        if tested["state"] != "fail":
            continue
        rule = ir["constraints"][tested["index"]]
        coeff = _residual(rule)
        low, high = _box(coeff, noise, fs)
        value = sum(a * values[k] for k, a in coeff.items())
        lo = value + _offset(coeff, low, fs)
        hi = value + _offset(coeff, high, fs)
        cmp = rule["cmp"]
        if cmp == "periodic_eq":
            p = Q(rule["period"])
            cut = (math.ceil(lo / p - Q(1, 2)) + Q(1, 2)) * p
            if lo <= cut <= hi:
                gap = cut
            else:
                gap = max((lo, hi), key=lambda v: core.distance(v, 0, p))
            residual = core.signed_delta(gap, 0, p)
        else:
            gap = hi if cmp == "<=" else lo if cmp == ">=" else max((lo, hi), key=abs)
            residual = gap
        t = (gap - lo) / (hi - lo) if hi != lo else Q(0)
        assignment = {k: low[k] + t * (high[k] - low[k]) for k in noise}
        return dict(
            index=tested["index"],
            controls=settings,
            noise=assignment,
            lhs_minus_rhs=gap,
            residual=residual,
            unit=tested["unit"],
            cmp=cmp,
            tol=rule.get("tol", 0),
        )
    return None


def _robust(ir, r, compiled, ports):
    result = dict(
        state="unknown",
        reason=None,
        witness=None,
        recheck=None,
        conditional=r["conditional"],
        counterexample=None,
    )
    if r["targets"] == "unknown":
        return dict(result, reason="invalid_optical_witness")
    if not r["accept"]:
        if (r["at_witness"] or r).get("physical_issue"):
            return dict(result, reason="unverified_optical_domain")
        return dict(result, state="not_requested", reason="no_accept_constraints")
    noise = r["noise"]
    for c in ir["constraints"]:
        if c["use"] in ("window", "domain") and any(_residual(c).get(k) for k in noise):
            return dict(result, reason="restricted_noise_domain")
    if r["nominal_domain"] == "fail" or r["targets"] == "fail":
        return dict(result, state="fail", reason="nominal_infeasible")
    if r["witness"] is not None:
        test = r["at_witness"]
        settings = r["witness"]
    else:
        test = r
        settings = {k: ir["factors"][k]["value"] for k in r["controls"]}
    example = _violation(ir, noise, settings, test["accept"])
    if example:
        example["scope"] = "nominal_witness" if r["witness"] is not None else "current_setting"
        result["counterexample"] = example
    rules = _robust_rules(ir, noise)
    if rules is None:
        return dict(result, state="fail", reason="noise_wider_than_tolerance")
    robust = solver.solve(dict(ir, constraints=rules))
    if robust["targets"] != "pass":
        return dict(result, state="fail", reason="no_joint_setting")
    candidate = robust["witness"]
    check = (
        r["at_witness"] if candidate == r["witness"] else _recheck(ir, candidate, compiled, ports)
    )
    if "physical_issue" in check:
        return dict(result, reason="unverified_optical_domain", recheck=check)
    if (
        not check["nominal"]
        or check["locked_domain"] != "pass"
        or any(x["state"] != "pass" for x in check["accept"])
    ):
        return dict(result, reason="recheck_failed", recheck=check)
    return dict(result, state="pass", witness=candidate, recheck=check)


def _conflict(ir, r):
    """Shrink a small infeasible target set without dropping any physical limits."""
    if r["targets"] != "fail":
        return None
    if r["nominal_domain"] == "fail":
        return {"reason": "empty_nominal_domain", "indices": []}
    indexed = list(enumerate(ir["constraints"]))
    indices = [i for i, c in indexed if c["use"] == "target"]
    if len(indices) > 16:
        return {"reason": "all_targets", "indices": indices}
    for k in indices[:]:
        trial = [
            c for i, c in indexed if c["use"] in ("domain", "window") or (i in indices and i != k)
        ]
        try:
            result = solver.solve(dict(ir, fields={}, outputs={}, constraints=trial))
        except core.Unknown:
            return {"reason": "partial_reduction", "indices": indices}
        if result["targets"] == "fail":
            indices.remove(k)
    return {"reason": "irreducible_targets", "indices": indices}


def _exact(ir, rows, report, compiled, ports):
    # One solver output group per selected scalar, preserving its physical name.
    ir = dict(ir, outputs={k: [k] for k in rows})
    r = _checked(ir, compiled, ports, report["point"])
    if "physical_issue" in r:
        report["physical_issue"] = r["physical_issue"]
    r["at_witness"] = _recheck(ir, r["witness"], compiled, ports)
    dimensions = r["reachable_dimension"]
    report.update(
        {
            k: r[k]
            for k in (
                "controls",
                "noise",
                "J",
                "E",
                "rank",
                "conditional",
                "nominal_domain",
                "locked_domain",
                "targets",
                "witness",
                "at_witness",
                "accept",
            )
        }
    )
    report.update(
        method="exact_affine",
        conflict=_conflict(ir, r),
        fields={k: r["fields"][k] for k in rows},
        while_others_held={k: v["while_others_held"] for k, v in r["branches"].items()},
        reachable_dimension=dimensions["joint"],
        reachable_while_others_held={
            k: v["while_others_held"] for k, v in dimensions["branches"].items()
        },
    )
    try:
        report["robust"] = _robust(ir, r, compiled, ports)
    except core.Unknown as exc:
        report["robust"] = dict(
            state="unknown", reason=str(exc), witness=None, recheck=None, counterexample=None
        )


def _vector(values, key):
    v, k = key.split(".")
    return values[v][k]


def _derivatives(doc, values, names):
    """Forward-mode differentiation of scalar expressions at one working point."""
    gradients = {}
    zero = [0.0] * len(names)
    fs = doc.get("factors", {})

    def term(t):
        if isinstance(t, str):
            if t.startswith("@"):
                value = fs[t[1:]]["value"]
                if type(value) not in (int, float, Q):
                    return None, None
                return float(value), [float(t[1:] == k) for k in names]
            value = _vector(values, t)
            if type(value) not in (int, float, Q):
                return None, None
            return float(value), gradients[t]
        if not isinstance(t, list):
            return float(t), zero
        op = t[0]
        if op == "lit":
            return None, None
        if op == "scale":
            a, g = term(t[4])
            k = float(t[1])
            return k * a, None if g is None else [k * x for x in g]
        a, g = term(t[1])
        if len(t) == 2:
            if op == "neg":
                v, k = -a, -1
            elif op == "sin":
                v, k = math.sin(a), math.cos(a)
            elif op == "cos":
                v, k = math.cos(a), -math.sin(a)
            elif op in ("abs", "sqrt") and a == 0:
                return 0, None
            elif op == "abs":
                v, k = abs(a), math.copysign(1, a)
            elif op == "sqrt":
                v, k = math.sqrt(a), 0.5 / math.sqrt(a)
            else:
                raise core.Unknown("unsupported derivative " + op)
            return v, None if g is None else [k * x for x in g]
        b, h = term(t[2])
        if op == "+":
            v, da, db = a + b, 1, 1
        elif op == "-":
            v, da, db = a - b, 1, -1
        elif op == "*":
            v, da, db = a * b, b, a
        elif op == "/":
            v, da, db = a / b, 1 / b, -(a / b) / b
        else:
            raise core.Unknown("unsupported derivative " + op)
        return v, None if g is None or h is None else [da * x + db * y for x, y in zip(g, h)]

    for v in doc["maps"][doc["root"]]["in"]:
        for field, t in doc["vectors"][v].get("v", {}).items():
            gradients[v + "." + field] = term(t)[1]
    for key in core.validate(doc, resolved=True):
        for ref, t in doc["maps"][key]["expr"].items():
            gradients[ref] = term(t)[1]
    return gradients


def _numeric_rank(matrix, tol):
    if any(v is None or not math.isfinite(v) for row in matrix for v in row):
        return None
    a = [row[:] for row in matrix]
    r = 0
    while r < len(a) and r < len(a[0]):
        # Complete pivoting keeps the same absolute cutoff in each subproblem.
        i, j = max(
            ((i, j) for i in range(r, len(a)) for j in range(r, len(a[0]))),
            key=lambda pair: abs(a[pair[0]][pair[1]]),
        )
        if abs(a[i][j]) <= tol:
            break
        a[r], a[i] = a[i], a[r]
        for row in a:
            row[r], row[j] = row[j], row[r]
        for k in range(r + 1, len(a)):
            p = a[k][r] / a[r][r]
            for j in range(r + 1, len(a[k])):
                a[k][j] -= p * a[r][j]
        r += 1
    return r


def _local(doc, rows, report, reason):
    fs = doc.get("factors", {})

    def continuous(role):
        return [
            k
            for k, f in sorted(fs.items())
            if f["role"] == role and f.get("range") and f["range"][0] < f["range"][1]
        ]

    controls, noise = continuous("control"), continuous("noise")
    values = report["point"]["vectors"]
    names = controls + noise
    grad = _derivatives(doc, values, names)
    gradients = [grad[k] if grad[k] is not None else [None] * len(names) for k in rows]
    if any(v is not None and not math.isfinite(v) for row in gradients for v in row):
        raise core.Unknown("nonfinite derivative")
    J = [g[: len(controls)] for g in gradients]
    E = [g[len(controls) :] for g in gradients]
    tol = max(1e-12, max((abs(v) for r in J for v in r if v is not None), default=0.0) * 1e-10)
    rank = _numeric_rank(J, tol)
    held = {}
    for i, row in enumerate(rows):
        held[row] = None if rank is None else rank - _numeric_rank(J[:i] + J[i + 1 :], tol)
    comparisons = report["point"]["comparisons"]
    report.update(
        method="local_jacobian",
        conflict=None,
        reason=reason,
        controls=controls,
        noise=noise,
        omitted_factors=[
            k for k, f in sorted(fs.items()) if f["role"] != "fixed" and k not in names
        ],
        J=J,
        E=E,
        rank=rank,
        rank_tolerance=tol,
        while_others_held=held,
        reachable_dimension=None,
        reachable_while_others_held={k: None for k in rows},
        conditional=any(c["use"] == "window" for c in comparisons),
        targets="unknown" if any(c["use"] == "target" for c in comparisons) else "not_requested",
        nominal_domain="unknown",
        locked_domain="unknown",
        witness=None,
        at_witness=None,
        fields={
            k: dict(value=_vector(values, k), unit=report["units"][k], locked=None, reach=None)
            for k in rows
        },
        accept=[
            dict(index=i, state="unknown")
            for i, c in enumerate(comparisons)
            if c["use"] == "accept"
        ],
        robust=dict(
            state="unknown", reason="local_only", witness=None, recheck=None, counterexample=None
        ),
    )


def diagnose(compiled, targets=None):
    """Analyze scalar rows. targets selects diagnostics, never drops constraints."""
    pipeline.validate_observations(compiled)
    ports = pipeline.optical_ports(compiled)
    point = evaluate(compiled)
    numeric = [
        v + "." + k
        for v, state in point["outputs"].items()
        for k, x in state.items()
        if type(x) in (int, float, Q)
    ]
    rows = numeric if targets is None else targets
    core.check(
        isinstance(rows, list)
        and all(isinstance(k, str) for k in rows)
        and len(set(rows)) == len(rows),
        "diagnostic rows must be unique names",
    )
    units = {}
    for k in rows:
        core.check(k.count(".") == 1, "expected vector.component")
        v, name = k.split(".")
        core.check(
            type(point["vectors"].get(v, {}).get(name)) in (int, float, Q),
            "unavailable numeric field " + k,
        )
        unit = compiled["units"][name]
        units[k] = unit["unit"] if isinstance(unit, dict) else unit
    fs = compiled.get("factors", {})
    units.update({k: f["unit"] for k, f in fs.items()})
    report = dict(
        format="HKSOP-diagnostics/1",
        rows=list(rows),
        units=units,
        point=point,
        operating_point={k: f["value"] for k, f in fs.items()},
        manufacturing_released=False,
    )
    try:
        _exact(solver.lower(compiled), rows, report, compiled, ports)
    except core.Unknown as exc:
        _local(compiled, rows, report, str(exc))
    for i, name in enumerate(rows):
        contributions = report["fields"][name]["contributions"] = {}
        for k, gain in zip(report["noise"], report["E"][i]):
            delta = None
            if report["method"] == "exact_affine":
                delta = sorted(gain * (v - fs[k]["value"]) for v in fs[k]["range"])
            contributions[k] = dict(gain=gain, delta=delta, source=fs[k].get("source"))
    return report
