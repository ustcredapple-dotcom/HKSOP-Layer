"""Separate receiver alignment from delivered power and Gaussian mode matching.

The screen follows physical *visits* in the unexpanded document. The numerical
check uses their compiled bench@1 expressions, with per-exit installation
offsets and a signed receiver datum. No visit creates a new control ID.
"""

from hksop.engine import linear, recovery, solver
from hksop.engine.pipeline import compile_case
from hksop.engine.point import evaluate
from hksop.language import core
from hksop.library import models

AXES = ("dx", "dh", "da", "db")
CLEAR = {"bench_space", "bench_hwp", "bench_qwp", "bench_dual"}
SPLITTERS = {"bench_pbs", "bench_sampler"}


def _axes(stage, fs):
    if stage["op"] != "bench_mirror":
        return []
    result = []
    for axis in ("turn", "tilt"):
        terms = []
        for item in stage["params"].get(axis, []):
            if isinstance(item, dict):
                if not item.get("gain", 1):
                    continue
                item = item["factor"]
            if isinstance(item, str) and item.startswith("@"):
                k = item[1:]
                f = fs[k]
                bounds = f.get("range")
                if f["role"] == "control" and (bounds is None or bounds[0] < bounds[1]):
                    terms.append(k)
        if not terms:
            return []
        result.extend(terms)
    return list(dict.fromkeys(result))


def _walk(doc, head, producer):
    """Return downstream-first (visit, exit, disturbance site) triples."""
    path = []
    port = head
    while port in producer:
        name = producer[port]
        m = doc["maps"][name]
        if len(m["in"]) != 1 or m["op"] not in models.OPS:
            raise core.Unknown("Need a physical single-input bench@1 path through " + name)
        index = m["out"].index(port)
        suffix = ""
        if m["op"] in SPLITTERS:
            suffix = (".T", ".R")[index]
        elif len(m["out"]) > 1:
            suffix = "." + port
        site = None if m["op"] == "bench_space" else name + suffix
        path.append((name, port, site))
        port = m["in"][0]
    return path


def _screen(doc, paths):
    fs = doc.get("factors", {})
    visits = doc["maps"]
    result, problems, owners, hardware = {}, [], {}, {}
    usage = {}
    for path in paths.values():
        for node, _, _ in path:
            usage[node] = usage.get(node, 0) + 1
    for head, path in paths.items():
        selected = []
        barriers = []
        devices = []
        controls = []
        sites = [s for _, _, s in path if s]
        # The first visit is the receiver. Steering mirrors themselves are
        # compensators. Every other reflection breaks the final clear segment.
        for name, _, site in path[1:]:
            m = visits[name]
            op = m["op"]
            if op in CLEAR:
                continue
            axes = _axes(m, fs)
            if axes:
                instance = m.get("hardware") or name
                selected.append(name)
                devices.append(instance)
                controls.extend(axes)
                if len(selected) == 2:
                    break
                continue
            barriers.append(site)
            # A common pair may be assigned to one reference behind a split.
            # A fixed fold, large transmission or a split BETWEEN steering
            # mirrors cannot be declared transparent by this exception.
            if op not in SPLITTERS or selected or usage[name] < 2:
                break
        entry = dict(
            receiver=path[0][0],
            mirrors=selected[::-1],
            controls=sorted(set(controls)),
            sites=sites[::-1],
            barriers=barriers[::-1],
            assignment="unassigned",
        )
        result[head] = entry
        if len(selected) != 2 or len(set(devices)) != 2 or len(set(controls)) < 4:
            problems.append(dict(code="no_independent_pair", head=head, barriers=entry["barriers"]))
            continue
        entry["assignment"] = "reference" if barriers else "local"
        for table, keys, code in (
            (owners, entry["controls"], "reused_control"),
            (hardware, devices, "reused_mirror"),
        ):
            for key in keys:
                other = table.setdefault(key, head)
                if other != head:
                    entry["assignment"] = "conflict"
                    problems.append(dict(code=code, id=key, heads=[other, head]))
    return result, problems


def _offset(term, fs, unit):
    """Only fixed values and explicit error IDs can enter the error budget."""
    if isinstance(term, list):
        core.check(
            len(term) == 3 and term[0] in ("+", "-"), "Sum or difference of named offsets expected"
        )
        for t in term[1:]:
            _offset(t, fs, unit)
    elif isinstance(term, str):
        core.check(term.startswith("@") and term[1:] in fs, "Unknown error factor " + term)
        f = fs[term[1:]]
        core.check(
            f["role"] in ("install", "noise", "fixed") and f["unit"] == unit,
            "Expected a compatible fixed, install or noise offset",
        )
    else:
        core.number(term)


def _project(doc, compiled, paths, offsets):
    """Apply errors at their actual exit before subsequent propagation."""
    fs = doc.get("factors", {})
    fields = {}
    maps = compiled["maps"]
    inputs = maps[doc["root"]]["in"]
    for v in inputs:
        data = doc["vectors"][v].get("v", {})
        for k in AXES:
            if k in data:
                fields[v + "." + k] = solver.affine_field(data[k], models.UNITS[k], fs, {})
    used = {v: (name, site) for path in paths.values() for name, v, site in path}
    for name in core.topology(doc):
        for v in maps[name]["out"]:
            if v not in used:
                continue
            site = used[v][1]
            for k in AXES:
                ref = v + "." + k
                if ref not in maps[name]["expr"]:
                    raise core.Unknown("Missing spatial field " + ref)
                term = maps[name]["expr"][ref]
                if site in offsets:
                    error = offsets[site][k]
                    _offset(error, fs, models.UNITS[k])
                    term = ["-" if v in paths else "+", term, error]
                try:
                    fields[ref] = solver.affine_field(term, models.UNITS[k], fs, fields)
                except KeyError as exc:
                    raise core.Unknown("Missing spatial dependency " + str(exc)) from exc
    return {v + "." + k: fields[v + "." + k]["coeff"] for v in paths for k in AXES}


def _rank(rows, fs, heads):
    controls = sorted(
        {
            k
            for r in rows.values()
            for k in r
            if k
            and fs[k]["role"] == "control"
            and (fs[k].get("range") is None or fs[k]["range"][0] < fs[k]["range"][1])
        }
    )
    J = [[r.get(k, 0) for k in controls] for r in rows.values()]
    joint = linear.rank(J)
    for i, entry in enumerate(heads.values()):
        local = J[4 * i : 4 * i + 4]
        entry["rank"] = linear.rank(local)
        assigned = [j for j, k in enumerate(controls) if k in entry["controls"]]
        entry["assigned_rank"] = linear.rank([[r[j] for j in assigned] for r in local])
        entry["while_others_held"] = joint - linear.rank(J[: 4 * i] + J[4 * i + 4 :])
    return dict(rank=joint, required_rank=len(rows), controls=controls, rows=list(rows), J=J)


def _control_windows(compiled, controls):
    """Respect direct travel limits. Do not certify unmodeled cross-axis restrictions."""
    if "contract" in compiled:
        raise core.Unknown("A separate observation contract must also be proved")

    def depends(t):
        if isinstance(t, list):
            if t[0] == "lit":
                return False
            return any(depends(i) for i in (t[4:] if t[0] == "scale" else t[1:]))
        if not isinstance(t, str):
            return False
        if t.startswith("@"):
            return t[1:] in controls
        return t in affected or t.rsplit(".", 1)[-1] in AXES

    affected = set()
    for node in core.topology(compiled):
        for ref, term in compiled["maps"][node]["expr"].items():
            if depends(term):
                affected.add(ref)
        for v in compiled["maps"][node]["out"]:
            if any(
                k in AXES or v + "." + k in affected for k in compiled["vectors"][v].get("v", {})
            ):
                raise core.Unknown("Check additional output assertions jointly")
    for rule in compiled.get("constraints", []):
        x, y = rule["lhs"], rule["rhs"]
        if not (depends(x) or depends(y)):
            continue
        if not (
            isinstance(x, str)
            and x.startswith("@")
            and x[1:] in controls
            and not isinstance(y, (list, str))
            and "period" not in rule
        ):
            raise core.Unknown("Check coupled alignment constraints jointly")
        k = x[1:]
        tol = rule.get("tol", 0)
        lo, hi = controls[k]
        if rule["cmp"] in (">=", "=="):
            lo = max(lo, core.number(y) - tol)
        if rule["cmp"] in ("<=", "=="):
            hi = min(hi, core.number(y) + tol)
        if lo > hi:
            return k
        controls[k] = [lo, hi]
    return None


def _coverage(rows, fs, observed, tolerances, budget, compiled):
    u, e, z = {}, {}, {}
    used = {k for r in rows.values() for k in r if k}
    for k in sorted(used):
        f = fs[k]
        if "choices" in f or f.get("range") is None:
            raise core.Unknown("Continuous range missing for " + k)
        if f["role"] == "control":
            u[k] = f["range"]
        elif f["role"] == "install" and k in observed:
            e[k] = f["range"]
        elif f["role"] in ("install", "noise"):
            z[k] = f["range"]
        else:
            raise core.Unknown("Unsupported alignment factor " + k)
    bounds = {h + "." + k: spec[k] for h, spec in tolerances.items() for k in AXES}
    if k := _control_windows(compiled, u):
        return dict(state="fail", reason="Empty declared travel for " + k)
    result = recovery.recover(rows, u, e, z, bounds, budget=budget)
    result["control_bounds"] = u
    result["observed_bounds"] = e
    result["hidden_bounds"] = z
    result["residuals"] = rows
    return result


def audit(request):
    """Verify the standard two-mirror architecture and its bounded spatial model."""
    core.keys(request, "document", "coupling budget")
    doc = core.loads(core.dumps(request["document"]))
    spec = request.get("coupling", {})
    core.keys(spec, "", "offsets tolerances observed")
    core.validate(doc)
    compiled = compile_case(doc, ["bench@1"])
    order = core.topology(doc)
    producer = {v: k for k in order for v in doc["maps"][k]["out"]}
    root = doc["maps"][doc["root"]]
    paths = {
        v: _walk(doc, v, producer)
        for v in root["out"]
        if v in producer and doc["maps"][producer[v]]["op"] == "bench_coupler"
    }
    if not paths:
        raise core.Unknown("Declare receiving bench_coupler outputs explicitly")
    dangling = [v for v in root["out"] if v not in paths]
    if dangling and doc.get("meta", {}).get("outputs") == "fiber":
        raise core.Unknown("Some fiber outputs have no physical receiver: " + ", ".join(dangling))
    for name in {k for path in paths.values() for k, _, _ in path}:
        models.validate_params(doc["maps"][name], doc.get("factors", {}))
    heads, issues = _screen(doc, paths)
    fs = doc.get("factors", {})
    offsets = spec.get("offsets", {})
    tolerances = spec.get("tolerances", {})
    observed = core.ids(spec.get("observed", []))
    core.check(
        all(k in fs and fs[k]["role"] == "install" for k in observed),
        "Only directly measured installation IDs may be observed",
    )
    sites = sorted({s for item in heads.values() for s in item["sites"]})
    for table, keys in ((offsets, set(sites)), (tolerances, set(heads))):
        core.check(
            isinstance(table, dict) and table.keys() <= keys, "Unknown offset or receiver ID"
        )
        for value in table.values():
            core.keys(value, " ".join(AXES))
    for name, data in tolerances.items():
        for k, x in data.items():
            if x is not None:
                core.check(core.number(x) >= 0, "Negative tolerance on " + name + "." + k)
    missing = dict(
        offsets=sorted(set(sites) - offsets.keys()),
        tolerances=sorted(set(heads) - tolerances.keys()),
    )
    result = dict(
        format="HKSOP-Coupling/1",
        scope="terminal_ray_alignment_only",
        heads=heads,
        issues=issues,
        missing=missing,
        manufacturing_released=False,
        units={k: models.UNITS[k] for k in AXES},
        coverage={"state": "unknown"},
    )
    try:
        working = evaluate(compiled)
        powers = {v: working["outputs"][v].get("power") for v in heads}
        dark = [v for v, x in powers.items() if x is None or x <= 0]
        result["illumination"] = dict(
            state="unknown" if dark or not working["inside_domain_and_windows"] else "pass",
            dark_or_unknown=dark,
            output_mw=powers,
            scope="declared_alignment_point",
        )
    except (core.Unknown, ValueError, ArithmeticError) as exc:
        result["illumination"] = dict(state="unknown", reason=str(exc))
    try:
        if any(
            x is None
            for table in (offsets, tolerances)
            for data in table.values()
            for x in data.values()
        ):
            raise core.Unknown("A declared offset or tolerance has no value")
        rows = _project(doc, compiled, paths, offsets)
        response = _rank(rows, fs, heads)
        result["spatial"] = response
        for head, entry in heads.items():
            if len(entry["mirrors"]) == 2 and entry["assigned_rank"] < 4:
                issues.append(dict(code="degenerate_pair", head=head, rank=entry["assigned_rank"]))
        if response["rank"] < response["required_rank"]:
            issues.append(
                dict(
                    code="insufficient_joint_rank",
                    rank=response["rank"],
                    required=response["required_rank"],
                )
            )
        if not any(missing.values()):
            result["coverage"] = _coverage(
                rows, fs, observed, tolerances, request.get("budget", 256), compiled
            )
        else:
            result["coverage"]["reason"] = "Complete every exit offset and receiver tolerance"
    except core.Unknown as exc:
        result["coverage"]["reason"] = str(exc)
    result["structure"] = "fail" if issues else ("pass" if "spatial" in result else "unknown")
    result["state"] = "fail" if issues else result["coverage"]["state"]
    if result["state"] == "pass" and result["illumination"]["state"] != "pass":
        result.update(
            state="unknown", reason="Supply a valid illuminated alignment point for each receiver"
        )
    return result


def screen(doc):
    """Attach a structural diagnostic even when an agent requests only optical power."""
    root = doc["maps"][doc["root"]]
    terminals = set(root["out"])
    if not any(
        m["op"] == "bench_coupler" and terminals.intersection(m["out"])
        for m in doc["maps"].values()
    ):
        if doc.get("meta", {}).get("outputs") != "fiber":
            return None
    try:
        return audit({"document": doc})
    except (core.Unknown, ValueError, KeyError, TypeError, ArithmeticError, IndexError) as exc:
        return dict(
            state="unknown", structure="unknown", reason=str(exc), manufacturing_released=False
        )
