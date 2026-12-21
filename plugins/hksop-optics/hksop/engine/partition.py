"""Exact power coordinates for lossless HWP/PBS trees with p or s input.

In the monotone 0..45 degree branch every split of a nonnegative incoming
power has an angle witness. Interpolate the powers first, recover angles last.
If actuators are tied, the untied tree is only an outer relaxation.
"""

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from fractions import Fraction as Q
from math import asin, degrees, sqrt

from hksop.engine.point import evaluate
from hksop.language import core
from hksop.library import models


@dataclass
class Tree:
    source: dict
    graph: dict
    branches: list
    leaves: set


def _power_term(expr):
    if type(expr) in (Q, int):
        return True
    if isinstance(expr, str):
        return expr.endswith(".power") and not expr.startswith("@")
    if isinstance(expr, list) and expr[0] in ("+", "-", "*", "/", "neg"):
        return all(_power_term(x) for x in expr[1:])
    return False


def project(source):
    """Recognize an exact sublanguage. Unsupported graphs stay with the usual solver."""
    bindings = source.get("meta", {}).get("resolution", {}).get("bindings", {})
    if not any(item["op"] == "bench_hwp" for item in bindings.values()) or "contract" in source:
        return None
    root = source["maps"][source["root"]]
    if len(root["in"]) != 1:
        return None
    start = root["in"][0]
    state = source["vectors"][start].get("v", {})
    if not {"power", "s1", "s2", "s3"} <= state.keys() or not all(
        type(v) in (Q, int) for v in state.values()
    ):
        return None
    models.validate_state(state)
    power = state["power"]
    if abs(state["s1"]) != power or state["s2"] or state["s3"]:
        return None
    for rule in source.get("constraints", []):
        if not all(_power_term(rule[k]) for k in ("lhs", "rhs")) or "period" in rule:
            return None
    graph = deepcopy(source)
    graph.pop("meta", None)
    controls = source.get("factors", {})
    graph["factors"] = {}
    rules = graph.setdefault("constraints", [])
    for key, port in graph["vectors"].items():
        if key == start:
            port["v"] = {"power": power}
        elif port.get("v", {}).keys() - {"power"} or not all(
            _power_term(v) for v in port.get("v", {}).values()
        ):
            return None
    occupied = set(graph["maps"]) | set(graph["vectors"]) | set(controls)
    inputs = {start: (state["s1"] >= 0, None)}
    branches = []
    for name in core.validate(source, resolved=True):
        m = graph["maps"][name]
        entry = bindings.get(name, {})
        op, p = entry.get("op"), entry.get("params", {})
        if (
            op not in ("bench_hwp", "bench_pbs", "bench_space")
            or "hardware" in m
            or "aperture" in p
            or p.get("eta", 1) != 1
            or (op == "bench_space" and type(p["length"]) not in (Q, int))
        ):
            return None
        if models.emit(dict(m, **entry)) != m["expr"]:
            return None
        origin = m["in"][0]
        prior = origin + ".power"
        is_p, axis = inputs[origin]
        first = m["out"][0]
        out = first + ".power"
        if op != "bench_pbs":
            if op == "bench_hwp":
                ref = p["axis"]
                if axis is not None or not isinstance(ref, str) or not ref.startswith("@"):
                    return None
                axis = ref[1:]
                f = controls[axis]
                if f["role"] != "control" or f.get("range") != [0, 45] or f.get("unit") != "deg":
                    return None
            inputs[first] = (is_p, axis)
            m["expr"] = {out: prior}
            continue
        if axis is None:
            return None
        second = m["out"][1]
        inputs[first], inputs[second] = (True, None), (False, None)
        flow = "flow_" + name
        while flow in occupied:
            flow = "_" + flow
        occupied.add(flow)
        graph["factors"][flow] = dict(role="control", unit="mW", value=0, range=[0, power])
        m["expr"] = {out: ["-", prior, "@" + flow], second + ".power": "@" + flow}
        rules.append(dict(use="domain", lhs=out, cmp=">=", rhs=0))
        branches.append(dict(axis=axis, splitter=name, parent=prior, reflected=flow, p_input=is_p))
    if (
        not branches
        or any(inputs[k][1] for k in root["out"])
        or {b["axis"] for b in branches} != controls.keys()
    ):
        return None
    return Tree(source, graph, branches, {k + ".power" for k in root["out"]})


def _power(field, flows):
    return sum(v * (flows[k] if k else 1) for k, v in field["coeff"].items())


def _restore_point(tree, fields, row):
    flows = row["controls"]
    ratios = {}
    for branch in tree.branches:
        incoming = _power(fields[branch["parent"]], flows)
        reflected = flows[branch["reflected"]]
        core.check(0 <= reflected <= incoming, "Invalid power allocation")
        if not incoming:
            continue
        value = Q(reflected if branch["p_input"] else incoming - reflected, incoming)
        name = branch["axis"]
        if name in ratios and value != ratios[name]:
            return name
        ratios[name] = value
    working = deepcopy(tree.source)
    angles = {}
    for k, f in working["factors"].items():
        # Dark subtrees leave their axis free unless it is also used in a lit branch.
        ratio = ratios.get(k, 0)
        known = {0: 0, Q(1, 4): 15, Q(1, 2): Q(45, 2), Q(3, 4): 30, 1: 45}
        angle = known[ratio] if ratio in known else degrees(asin(sqrt(float(ratio)))) / 2
        f["value"] = Q(str(angle))
        angles[k] = angle
    point = evaluate(working)
    residuals = [
        abs(float(point["vectors"][port]["power"]) - float(_power(fields[port + ".power"], flows)))
        for port in point["vectors"]
    ]
    row.update(
        flows_mw=flows,
        sin_squared_2theta=ratios,
        controls=angles,
        free_controls=sorted(angles.keys() - ratios.keys()),
        replay_error_mw=max(residuals),
        numeric_constraints_met=all(x["satisfied"] for x in point["comparisons"]),
    )
    return None


def lift(tree, table, report):
    """Recover the actuator IDs and the exact sine-square relation, not just rounded angles."""
    shared = {k for k, n in Counter(b["axis"] for b in tree.branches).items() if n > 1}
    report.update(
        scope="ideal lossless p/s HWP and PBS tree, real-angle power law",
        flow_ranges_mw=report["controls"],
        branches=tree.branches,
        controls={k: f["range"] for k, f in tree.source["factors"].items()},
        coordinates="gains in reflected-power coordinates, angles in degrees",
    )
    if shared:
        report["relaxed_fields"] = report.pop("fields")
    if report["state"] != "pass":
        return report
    rows = report.pop("policy")
    setting = report.pop("setting", None)
    report.pop("extension")
    forced = all(k in report["requests"] and not report["tolerances"][k] for k in tree.leaves)
    for row in rows:
        conflict = _restore_point(tree, table["fields"], row)
        if conflict:
            message = "Conflicting split ratios at shared axis " + conflict
            if forced:
                return dict(report, state="fail", reason=message, counterexample=row["request"])
            return dict(report, state="unknown", reason=message + " in one relaxed solution")
    for axis in sorted(shared):
        # A constant ratio imposes a linear equality in flow coordinates. Different
        # corner ratios need a separate proof before allowing continuous queries.
        ratios = {v[axis] for row in rows if axis in (v := row["sin_squared_2theta"])}
        if len(ratios) > 1:
            return dict(report, state="unknown", reason="Unverified shared ratio between requests")
    report["policy"] = rows
    report["extension"] = (
        "Interpolate flows_mw first. Recover sin²(2θ) from each lit split, then invert on [0,45] degrees."
    )
    if setting is not None:
        if _restore_point(tree, table["fields"], setting):
            raise core.Unknown("An interpolated split does not respect a shared actuator")
        report["setting"] = setting
    return report
