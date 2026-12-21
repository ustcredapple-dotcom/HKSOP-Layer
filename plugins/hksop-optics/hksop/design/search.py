"""Bounded, domain-independent graph search. Rules are data, never executable code."""

from collections import deque

from hksop.design.document import Design
from hksop.engine.analysis import diagnose
from hksop.engine.coupling import screen
from hksop.engine.pipeline import compile_case
from hksop.engine.point import evaluate
from hksop.language import core


def _replay(compiled, witness):
    """Check the resulting optical state and all nominal constraints, even for pure targets."""
    if witness is None:
        return "missing_witness"
    fs = {
        k: dict(f, value=witness.get(k, f["value"])) for k, f in compiled.get("factors", {}).items()
    }
    try:
        point = evaluate(dict(compiled, factors=fs))
    except (ValueError, ArithmeticError, RuntimeError) as exc:
        return "witness_replay_failed: " + str(exc)
    if not all(c["satisfied"] for c in point["comparisons"]):
        return "witness_replay_failed"


def search(problem, *, budget=128):
    """Explore user-supplied rewrite systems, preserving the parent's C and boundary.

    Unknown or unsupported leaves and numerical samples never count as proof.
    """
    core.keys(problem, "document rules", "models standards targets requirements catalogs")
    if type(budget) is not int or not 1 <= budget <= 4096:
        raise ValueError("budget must be in [1,4096]")
    start = Design(problem["document"], problem.get("requirements"))
    rules = problem["rules"]
    if not isinstance(rules, dict) or any(not isinstance(v, list) or not v for v in rules.values()):
        raise ValueError("rules must map operation names to non-empty lists")
    if set(rules) & {"group", "expr"}:
        raise ValueError("rewrite a named unresolved operation")
    standards = problem.get("standards", [])
    if not isinstance(standards, list) or not all(
        isinstance(s, dict)
        and isinstance(s.get("rules"), list)
        and all(isinstance(c, dict) for c in s["rules"])
        for s in standards
    ):
        raise ValueError("standards must be a list of policies with rules")
    initial = start.document
    inputs = initial["maps"][initial["root"]]["in"]
    # A candidate may add tests, but it cannot supply its own entire objective.
    goal = (
        any(c["use"] in ("target", "accept") for c in initial.get("constraints", []))
        or any(v.get("v") for k, v in initial["vectors"].items() if k not in inputs)
        or any(c.get("use") in ("target", "accept") for s in standards for c in s["rules"])
    )
    limited = False
    queue, visited = deque([(start, [])]), set()
    trials, results = [], []
    while queue and len(trials) < budget:
        design, path = queue.popleft()
        if design.rev in visited:
            continue
        visited.add(design.rev)
        d = design.document
        key = next((k for k, m in d["maps"].items() if m["op"] in rules), None)
        if key:
            op = d["maps"][key]["op"]
            trials.append(dict(state="expand", map=key, op=op, rev=design.rev))
            for i, rule in enumerate(rules[op]):
                if len(queue) + len(trials) >= budget:
                    # Preserve the remaining budget for nodes already in the queue.
                    limited = True
                    break
                try:
                    child = Design.from_dict(design.as_dict())
                    child.replace(key, rule, expected_rev=design.rev)
                    queue.append((child, path + [[key, i]]))
                except (
                    ValueError,
                    KeyError,
                    TypeError,
                    IndexError,
                    AttributeError,
                    ArithmeticError,
                    RuntimeError,
                ) as exc:
                    trials.append(
                        dict(
                            state="unknown" if isinstance(exc, RuntimeError) else "invalid",
                            reason=str(exc),
                            map=key,
                            choice=i,
                            choices=path,
                        )
                    )
            continue
        try:
            c = compile_case(
                d,
                problem.get("models", ["bench@1"]),
                standards=standards,
                catalogs=problem.get("catalogs", []),
            )
            r = diagnose(c, problem.get("targets"))
            robust = r.get("robust") or {}
            state = robust.get("state", "unknown")
            reason = robust.get("reason")
            if r["targets"] == "fail":
                state, reason = "fail", "nominal_infeasible"
            elif state == "not_requested":
                if r["targets"] == "pass" and not r.get("accept"):
                    state, reason = "pass", "nominal_targets_only"
                else:
                    state, reason = "unknown", "no_proved_objective"
            if "contract" in c or not goal:
                state, reason = (
                    "unknown",
                    "unsupported_contract" if "contract" in c else "missing_objective",
                )
            elif problem.get("requirements") and state == "pass":
                state, reason = "unknown", "additional_requirements_not_evaluated"
            witness = robust.get("witness")
            if witness is None and state == "pass":
                witness = r.get("witness")
            if state == "pass":
                error = _replay(c, witness)
                if error:
                    state, reason = "unknown", error
            if problem.get("catalogs") or standards:
                design.record(
                    "bindings", {"catalogs": problem.get("catalogs", []), "standards": standards}
                )
            if alignment := screen(d):
                design.record("coupling", alignment)
                if state == "pass" and alignment["structure"] == "fail":
                    state, reason = "fail", "receiver_alignment_structure"
                elif state == "pass" and alignment["state"] != "pass":
                    state, reason = "unknown", "receiver_alignment_unverified"
            design.record("compiled", c)
            design.record("analysis", r)
            cost = sum(m["op"] != "group" for m in d["maps"].values())
            trials.append(
                dict(
                    state=state,
                    choices=path,
                    leaf_count=cost,
                    coupling=alignment,
                    rev=design.rev,
                    targets=r["targets"],
                    counterexample=robust.get("counterexample"),
                    conflict=r.get("conflict"),
                    reason=reason,
                    conditional=r["conditional"],
                    nominal_witness=r["witness"],
                    witness=witness if state == "pass" else None,
                )
            )
            results.append(
                ({"pass": 0, "unknown": 1, "fail": 2}[state], cost, len(trials) - 1, design)
            )
        except (
            RuntimeError,
            ValueError,
            TypeError,
            KeyError,
            ArithmeticError,
            IndexError,
            AttributeError,
        ) as exc:
            trials.append(
                dict(
                    state="unknown" if isinstance(exc, RuntimeError) else "invalid",
                    reason=str(exc),
                    choices=path,
                )
            )
    winner = min(results) if results else None
    state = trials[winner[2]]["state"] if winner else "unknown"
    limited = limited or bool(queue)
    if state == "fail" and (limited or any(t["state"] in ("invalid", "unknown") for t in trials)):
        state = "unknown"
    return dict(
        state=state,
        scope="supplied rewrites and declared constraints only",
        budget_exhausted=limited,
        tried=trials,
        conditional=bool(winner and trials[winner[2]]["conditional"]),
        selected=winner[3].as_dict() if state == "pass" else None,
        manufacturing_released=False,
    )
