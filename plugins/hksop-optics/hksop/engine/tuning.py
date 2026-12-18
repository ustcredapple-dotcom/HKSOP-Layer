"""Infer the RF response of a composed map, without changing the beam vector."""

from copy import deepcopy

from hksop.engine import coverage, linear, polynomial, rf_domain
from hksop.engine.point import evaluate
from hksop.language import core, tuning


def _actuators(doc):
    """Deduplicate shared physical channels before counting degrees of freedom."""
    controls, visits = {}, {}
    bindings = doc.get("meta", {}).get("resolution", {}).get("bindings", {})
    for name, binding in bindings.items():
        if binding["op"] != "bench_aom_rf":
            continue
        p = binding["params"]
        visits[name] = dict(device=p["device"], order=p["order"], source=p["calibration"]["source"])
        for slot in ("rf", "drive"):
            key = p[slot][1:]
            visits[name][slot] = key
            f = doc["factors"][key]
            if f.get("choices") and f["role"] != "fixed":
                raise core.Unknown("discrete RF settings require a separate coverage proof")
            a, b = f["range"] if f["role"] == "control" else [f["value"]] * 2
            a, b = core.number(a), core.number(b)
            supplied = f["value"] not in (None, "*")
            ref = core.number(f["value"]) if supplied else (a + b) / 2
            controls[key] = dict(
                unit=f["unit"],
                role=f["role"],
                range=[a, b],
                value=ref,
                reference="given" if supplied else "midpoint",
            )
            doc["factors"][key]["value"] = ref
    if not visits:
        raise core.Unknown("no calibrated RF map bound to this graph")
    names = [k for k, v in controls.items() if v["range"][0] != v["range"][1]]
    return controls, visits, names


def _response(poly, names, point, box, unit):
    lo, hi, exact = polynomial.bounds(poly, box)
    slopes = {k: polynomial.derivative(poly, i) for i, k in enumerate(names)}
    via = [k for k, p in slopes.items() if p]
    return dict(
        unit=unit,
        value=polynomial.value(poly, point),
        tunable=bool(via),
        via=via,
        range=[lo, hi] if exact else None,
        enclosure=[lo, hi],
        jacobian={k: polynomial.value(p, point) for k, p in slopes.items()},
        terms=[
            dict(coefficient=c, powers={name: n for name, n in zip(names, key) if n})
            for key, c in sorted(poly.items())
        ],
    )


def _checks(doc):
    """Include compiled standards and port assertions in the sweep proof."""
    units, periods = core.dimensions(doc["units"])
    checks = list(doc.get("constraints", []))
    for m in doc["maps"].values():
        if m["op"] != "expr":
            continue
        for v in m["out"]:
            for k, term in doc["vectors"][v].get("v", {}).items():
                checks.append(dict(use="accept", lhs=v + "." + k, cmp="==", rhs=term))
    for c in checks:
        if core.comparison(c, periods, units, doc["factors"]) is not None:
            raise core.Unknown("periodic constraint on RF sweep")
    return checks


def _interval_check(poly, box, low, high):
    a, b, exact = polynomial.bounds(poly, box)
    ok = (low is None or a >= low) and (high is None or b <= high)
    return dict(state="pass" if ok else "fail" if exact else "unknown", enclosure=[a, b])


def _stage(doc, stage, polys, box, point, names, hold, powers):
    status, settings, issue = coverage.seek(polys, box, point, stage)
    result = dict(name=stage["name"], state=status)
    if settings is None:
        result.update(
            component=issue,
            reason="unreachable target" if status == "fail" else "no proven witness",
        )
        return result
    # A candidate only counts after replay through the original optical graph.
    candidate = deepcopy(doc)
    controls = dict(zip(names, settings, strict=True))
    for k, x in controls.items():
        candidate["factors"][k]["value"] = x
    replay = evaluate(candidate)
    for key, (lo, hi) in hold.items():
        v, field = key.split(".")
        if not lo <= replay["vectors"][v][field] <= hi:
            return dict(
                name=stage["name"], state="unknown", reason="candidate violates hold on " + key
            )
    actual = {}
    for ref in stage["targets"]:
        v, field = ref.split(".")
        actual[ref] = replay["vectors"][v][field]
        if field == "freqShift" and replay["vectors"][v]["power"] <= 0:
            status = "fail" if powers[v + ".power"][1] == 0 else "unknown"
            return dict(name=stage["name"], state=status, reason="dark output at " + v)
    if not all(c["satisfied"] for c in replay["comparisons"]) or any(
        abs(actual[k] - goal) > stage.get("tolerance", {}).get(k, 0)
        for k, goal in stage["targets"].items()
    ):
        return dict(name=stage["name"], state="unknown", reason="candidate failed replay")
    return dict(name=stage["name"], state="pass", settings=controls, actual=actual)


def tune(compiled, targets=None, request=None):
    """Certify static RF capabilities. Non-RF degrees of freedom stay at their values."""
    doc = deepcopy(compiled)
    if "contract" in doc:
        raise core.Unknown("quantified observation contracts require a separate proof")
    controls, visits, names = _actuators(doc)
    root = doc["maps"][doc["root"]]
    reference = evaluate(doc)
    if request is None:
        request = {"format": tuning.FORMAT}
    if targets is None:
        targets = [
            v + "." + k
            for v in root["out"]
            for k in reference["outputs"][v]
            if k in ("power", "freqShift", "dx", "da", "dh", "db")
        ]
    fields = tuning.validate(doc, targets, request)
    point = tuple(controls[k]["value"] for k in names)
    box = tuple(tuple(controls[k]["range"]) for k in names)
    checks = _checks(doc)
    residuals = {f"~{i}": ["-", c["lhs"], c["rhs"]] for i, c in enumerate(checks)}
    physical, inequalities = rf_domain.physical_terms(doc, fields)
    polys = polynomial.expand(
        doc, names, list(dict.fromkeys(fields + physical)), expressions=residuals | inequalities
    )
    powers = rf_domain.verify_states(polys, box, physical, inequalities)
    rows = {
        t: _response(polys[t], names, point, box, doc["units"][t.split(".")[1]]) for t in fields
    }
    rf_domain.observable(rows, powers)
    for t, row in rows.items():
        port, key = t.split(".")
        core.check(
            row["value"] == reference["vectors"][port][key], "point and tuning models disagree"
        )
    hold = {t: _interval_check(polys[t], box, *span) for t, span in request.get("hold", {}).items()}
    constraints = []
    for i, c in enumerate(checks):
        tol = c.get("tol", 0)
        low = None if c["cmp"] == "<=" else -tol
        high = None if c["cmp"] == ">=" else tol
        result = _interval_check(polys[f"~{i}"], box, low, high)
        constraints.append(dict(index=i, use=c["use"], **result))
    ranges = request.get("ranges", {})
    joint = coverage.coverage(polys, box, ranges) if ranges else None
    if joint and joint["state"] == "pass":
        joint = rf_domain.illumination(polys, powers, ranges, box, point) or joint
        if any(item["state"] != "pass" for item in hold.values()) and joint["state"] == "pass":
            joint = dict(state="unknown", reason="hold not proved for this sweep")
    stages = [
        _stage(doc, s, polys, box, point, names, request.get("hold", {}), powers)
        for s in request.get("stages", [])
    ]
    # A constraint can restrict the feasible settings. A raw positive range
    # result then cannot certify the constrained system.
    states = {item["state"] for item in [*hold.values(), *stages]}
    if any(c["state"] != "pass" for c in constraints):
        states.add("unknown")
        if joint and joint["state"] == "pass":
            joint = dict(state="unknown", reason="graph constraints not proved across the RF box")
    if joint:
        states.add(joint["state"])
    rank_fields = list(ranges) or [k for k in fields if k.split(".")[0] in root["out"]]
    rank = linear.rank([list(rows[k]["jacobian"].values()) for k in rank_fields])
    return dict(
        state="fail" if "fail" in states else "unknown" if "unknown" in states else "pass",
        scope="static RF response on the declared control box, other factors at their values",
        mapping=dict(id=doc["root"], fields=rows, controls=controls, visits=visits),
        local=dict(
            fields=rank_fields,
            axes=names,
            rank=rank,
            interior=all(a < x < b for (a, b), x in zip(box, point)),
        ),
        joint=joint,
        hold=hold,
        constraints=constraints,
        stages=stages,
        manufacturing_released=False,
    )
