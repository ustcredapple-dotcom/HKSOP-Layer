"""Replay small instances of HKsop.lean with Python sets.

A relation is a table of outcome sets. With one request, R and G each
reduce to a single row. We omit Unit labels except in lost_branch.
These finite checks illustrate the Lean theorems on specific inputs.
"""


def check(label, actual, expected):
    """Keep all checks active under python -O."""
    if actual != expected:
        raise SystemExit(f"FAIL {label}: expected {expected!r}, got {actual!r}")


def safe(behavior, goal):
    """Keep a fixed plan only if every possible outcome meets the goal."""
    return {plan for plan, outcomes in behavior.items() if outcomes <= goal}


def seq(plans, behavior):
    """Collect outcomes after hiding the intermediate plan."""
    return {outcome for plan in plans for outcome in behavior[plan]}


def coverage(plans, behavior):
    """For our single input, each generated plan must have a run."""
    return bool(plans) and all(behavior[plan] for plan in plans)


def strict_synth(behavior, goal):
    """Lean strictSynth for a single input: require a nonempty row at this stage."""
    return {plan for plan, outcomes in behavior.items() if outcomes and outcomes <= goal}


def example():
    """Example.marginal, complete_cases, choice_iff and end_to_end."""
    signs = {False, True}
    pairs = {(a, b) for a in signs for b in signs}
    apparatus = {"shared": {(s, s) for s in signs}, "separate": pairs}
    goal = {(a, b) for a, b in pairs if a == b}
    generator = {"careful": {"shared"}, "mixed": {"shared", "separate"}}

    for plan, outcomes in apparatus.items():
        check(f"{plan} first marginal", {a for a, _ in outcomes}, signs)
        check(f"{plan} second marginal", {b for _, b in outcomes}, signs)
        check(f"{plan} joint outcomes", len(outcomes), 2 if plan == "shared" else 4)
        print(f"{plan}: {len(outcomes)} joint outcomes, both signs at each port")

    # One acceptable pair would admit both plans. A guarantee uses the entire row.
    possible = {k for k, row in apparatus.items() if row & goal}
    safe_plans = safe(apparatus, goal)
    check("possible", possible, {"shared", "separate"})
    check("safe", safe_plans, {"shared"})
    print("Equal signs are possible for shared and separate, guaranteed only for shared.")

    # Keep the plan in each full run. Two plans may produce the same output pair.
    check("Example.choice_iff", safe(generator, safe_plans), {"careful"})
    staged = strict_synth(generator, strict_synth(apparatus, goal))
    for maker, plans in generator.items():
        covered = coverage(plans, apparatus)
        check(f"Example.complete_cases: {maker}", covered, True)
        runs = {(plan, pair) for plan in plans for pair in apparatus[plan]}
        failures = {(plan, pair) for plan, pair in runs if pair not in goal}
        check(f"{maker} run count", len(runs), 2 if maker == "careful" else 6)
        check(f"{maker} failures", len(failures), 0 if maker == "careful" else 2)
        by_stage = maker in staged
        by_run = covered and not failures
        check(f"Stack.recursive_closure: {maker}", by_stage, by_run)
        check(f"Example.end_to_end: {maker}", by_run, maker == "careful")
        print(
            f"{maker}: coverage={covered}, staged={by_stage}, "
            f"end-to-end={by_run}, {len(runs)} runs, {len(failures)} failures"
        )
        if maker == "mixed":
            witness = ("separate", (False, True))
            check("Example.choice_iff counterexample", witness in failures, True)
            print("  mixed can choose separate and produce (false, true).")


def lost_branch():
    """HKsop.lost_branch: the false branch disappears under composition."""
    plans = {False, True}
    behavior = {False: set(), True: {()}}
    goal = {()}
    visible = seq(plans, behavior)
    check("lost_branch visible outcomes", visible, {()})
    check("lost_branch visible goal", visible <= goal, True)
    check("lost_branch vacuous inclusion", safe(behavior, goal), plans)
    missing = {plan for plan in plans if not behavior[plan]}
    check("lost_branch missing plan", missing, {False})
    check("lost_branch coverage", coverage(plans, behavior), False)
    checked = strict_synth({(): plans}, strict_synth(behavior, goal))
    check("lost_branch checked generator", checked, set())
    print("lost_branch: true returns (), false has no run. The visible output passes.")
    print("  The empty row satisfies inclusion vacuously. Branch coverage fails.")


def subsets(items):
    """Include the empty set, since the law also applies to empty R and G."""
    rows = [set()]
    for item in items:
        rows += [row | {item} for row in rows]
    return rows


def adjunction():
    """Check seq(R, B) <= G iff R <= safe(B, G) for one request."""
    plans = ("k0", "k1", "k2")
    results = ("z0", "z1", "z2")
    selections = subsets(plans)
    goals = subsets(results)
    nonempty = [row for row in goals if row]
    relations = checks = 0

    # Each of the three plans has seven possible nonempty rows.
    tables = ((a, b, c) for a in nonempty for b in nonempty for c in nonempty)
    for rows in tables:
        behavior = dict(zip(plans, rows, strict=True))
        relations += 1
        for selection in selections:
            outputs = seq(selection, behavior)
            for goal in goals:
                left = outputs <= goal
                right = selection <= safe(behavior, goal)
                if left != right:
                    raise SystemExit(f"FAIL adjunction: R={selection}, B={behavior}, G={goal}")
                checks += 1

    check("relations with nonempty rows", relations, 343)
    check("adjunction checks", checks, 21952)
    print(f"adjunction: 3 plans, 3 results, {relations} relations with nonempty rows")
    print(
        f"  {relations} x {len(selections)} choices of R x {len(goals)} goals"
        f" = {checks} checks passed."
    )


if __name__ == "__main__":
    example()
    lost_branch()
    adjunction()
