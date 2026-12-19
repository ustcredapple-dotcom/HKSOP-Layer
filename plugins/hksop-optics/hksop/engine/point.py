"""Evaluate a validated expression graph at one declared working point.

This deliberately never searches, clips a beam, or certifies a noise interval.
"""

import math
import operator
from fractions import Fraction as Q

from hksop.engine import entrance
from hksop.engine.pipeline import validate_rf_maps
from hksop.language import core
from hksop.library import models

_UNARY = {"neg": operator.neg, "abs": abs, "sqrt": math.sqrt, "sin": math.sin, "cos": math.cos}
_BINARY = {"+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv}


def evaluate(doc):
    order = core.validate(doc, resolved=True)
    validate_rf_maps(doc)
    fs = doc.get("factors", {})
    root = doc["maps"][doc["root"]]
    fields, states = {}, {}
    bindings = doc.get("meta", {}).get("resolution", {}).get("bindings", {})
    optical = set()
    for k, binding in bindings.items():
        if binding["op"] in models.OPS:
            stage = dict(doc["maps"][k], **binding)
            models.validate_params(stage, fs)
            optical.update(stage["in"] + stage["out"])

    def expr(x):
        if x is None or x == "*":
            raise core.Unknown("unresolved component")
        if type(x) in (int, Q):
            return x
        if isinstance(x, str):
            if x.startswith("@"):
                val = fs[x[1:]]["value"]
                if val is None or val == "*":
                    raise core.Unknown("unknown factor " + x)
                return val
            return fields[x]
        op = x[0]
        if op == "lit":
            return x[1]
        if op == "scale":
            return x[1] * expr(x[4])
        args = [expr(t) for t in x[1:]]
        if any(type(a) not in (Q, float, int) for a in args):
            raise ValueError("numeric operands required")
        if op in _UNARY:
            return _UNARY[op](args[0])
        if op == "/" and not any(type(t) is float for t in args):
            return Q(*args)
        return _BINARY[op](*args)

    def put(name, value):
        v, key = name.split(".")
        if type(value) is float and not math.isfinite(value):
            raise ValueError("nonfinite value at " + name)
        fields[name] = value
        states.setdefault(v, {})[key] = value

    for v in root["in"]:
        for key, x in doc["vectors"][v].get("v", {}).items():
            put(v + "." + key, expr(x))
    assertions = []
    for k in order:
        m = doc["maps"][k]
        for name, x in m["expr"].items():
            put(name, expr(x))
        for v in m["out"]:
            for key, x in doc["vectors"][v].get("v", {}).items():
                assertions.append(dict(use="accept", lhs=v + "." + key, cmp="==", rhs=x))
    for v in optical:
        models.validate_state(states[v])

    units, periods = core.dimensions(doc["units"])
    rows = []
    for c in doc.get("constraints", []) + assertions:
        lhs, rhs = expr(c["lhs"]), expr(c["rhs"])
        period = core.comparison(c, periods, units, fs)
        tol = c.get("tol", 0)
        if type(lhs) in (str, bool) or type(rhs) in (str, bool):
            if c["cmp"] != "==" or tol or type(lhs) is not type(rhs):
                raise ValueError("only exact label comparisons are defined")
            delta, ok = None, lhs == rhs
        else:
            delta = lhs - rhs
            if period is not None:
                delta = (delta + period / 2) % period - period / 2
            ok = {"==": abs(delta) <= tol, "<=": delta <= tol, ">=": delta >= -tol}[c["cmp"]]
        rows.append(dict(use=c["use"], residual=delta, satisfied=ok, source=c.get("source")))
    checks = entrance.visits(doc, states)
    # A finite, known stop is a domain condition for the bound map. An unbound
    # graph can still be traced, without establishing engineering feasibility.
    for name, check in checks.items():
        if check["state"] == "fail":
            rows.append(
                dict(
                    use="domain",
                    residual=check["margin_mm"],
                    satisfied=False,
                    source=f"{name} projected aperture (radial margin mm)",
                )
            )
    states_seen = {row["state"] for row in checks.values()}
    aperture_state = next(
        (s for s in ("fail", "unknown", "pass") if s in states_seen), "not_applicable"
    )
    available = all(x["satisfied"] for x in rows if x["use"] in ("window", "domain"))
    return {
        "scope": "working_point_only",
        "apertures": checks,
        "aperture_state": aperture_state,
        "inside_domain_and_windows": available,
        "vectors": states,
        "outputs": {v: states[v] for v in root["out"]},
        "comparisons": rows,
        "manufacturing_released": False,
    }
