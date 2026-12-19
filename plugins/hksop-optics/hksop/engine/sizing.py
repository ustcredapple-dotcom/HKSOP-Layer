"""Filter catalog apertures per visit and intersect options for shared hardware."""

from hksop.engine import entrance
from hksop.language import core
from hksop.library import aperture, catalog, kits


def rank(parts):
    return sorted(
        parts,
        key=lambda row: (
            row.get("diameter_mm") or row.get("edge_mm") or row.get("clear_mm") or float("inf"),
            row["sku"],
        ),
    )


def select(rows, rule, wavelength):
    core.keys(rule, "incidence_deg", "radius_mm qRe qIm max_loss offset_mm")
    if "qRe" in rule or "qIm" in rule:
        core.check("radius_mm" not in rule, "Specify q or a radius")
        w = aperture.radius_mm(dict(rule, **{"lambda": wavelength}))
    else:
        w = rule.get("radius_mm")
    args = dict(
        radius_mm=w,
        incidence_deg=rule["incidence_deg"],
        offset_mm=rule.get("offset_mm", 0),
        max_loss=rule.get("max_loss"),
    )
    aperture.factor(args["max_loss"])
    groups = {"pass": [], "fail": [], "unknown": []}
    for row in rank(rows):
        check = entrance.screen(row, args)
        groups[check["state"]].append(dict(row, aperture=check))
    passing = groups["pass"]
    return dict(
        candidates=passing,
        matched=len(passing),
        selected=passing[0]["sku"] if passing else None,
        rejected=groups["fail"],
        pending=groups["unknown"],
        scope="catalog and projected aperture only",
        manufacturing_released=False,
    )


def options(node, vector, factors, filters=None):
    kind = node["op"].removeprefix("bench_")
    if kind == "aom_rf":
        kind = "aom"
    criteria = dict(filters or {})
    core.check(not criteria.keys() & {"kind", "sku", "wavelength_nm"}, "Reserved catalog field")
    if kind == "lens":
        focal = node["params"]["focal"]
        if isinstance(focal, str):
            focal = factors[focal[1:]]["value"]
        core.check(criteria.get("focal_mm", focal) == focal, "Conflicting lens focal length")
        criteria["focal_mm"] = focal
    if kind == "aom":
        rf = node["params"]["rf"]
        if isinstance(rf, str):
            rf = factors[rf[1:]]["value"]
        if node["op"] == "bench_aom_rf":
            # No catalog calibration links these components to a scan interval.
            return kind, []
        core.check(criteria.get("rf_mhz", rf) == rf, "Conflicting AOM frequency")
        criteria["rf_mhz"] = rf
    wave = vector.get("lambda")
    if wave is None:
        raise core.Unknown("Wavelength missing from incident vector")
    return kind, catalog.select(kind, wave, **criteria)


def graph(compiled, trace, filters, preference):
    table = catalog.catalog()
    maps = compiled["maps"]
    factors = compiled.get("factors", {})
    bindings = compiled.get("meta", {}).get("resolution", {}).get("bindings", {})
    visits = {}
    eligible = {}
    core.check(filters.keys() <= trace["apertures"].keys(), "Filter targets an unknown optical map")
    for name, condition in trace["apertures"].items():
        key = condition["station"]
        v = trace["vectors"][condition["port"]]
        node = bindings[name]
        criteria = filters.get(name, {})
        core.check(isinstance(criteria, dict), "Expected per-map filters")
        if node["op"] == "bench_kit":
            sku = node["params"]["kit"]
            audit = kits.check_part(sku, criteria)
            check = dict(condition, catalog_check=audit)
            if audit["state"] != "pass" and check["state"] != "fail":
                check.update(
                    state=audit["state"], reason="Kit does not establish requested filters"
                )
            checks = {sku: check}
        else:
            _, skus = options(node, v, factors, filters.get(name))
            args, _ = entrance.inputs(node, v, factors)
            fixed = key.split("/", 1)[0]
            if fixed in table:
                skus = [s for s in skus if s == fixed]
            checks = {s: entrance.screen(table[s], args, installed=fixed == s) for s in skus}
        valid = {sku for sku, check in checks.items() if check["state"] == "pass"}
        eligible[key] = eligible.get(key, valid) & valid
        visits[name] = dict(station=key, input=maps[name]["in"][0], checks=checks)
    selected = {}
    for station, skus in eligible.items():
        choices = rank([table.get(s, {"sku": s}) for s in skus])
        ordered = [row["sku"] for row in choices]
        selected[station] = next(
            (s for s in preference if s in skus), ordered[0] if ordered else None
        )
    return dict(
        state="candidate"
        if selected and all(selected.values()) and all(r["satisfied"] for r in trace["comparisons"])
        else "unknown",
        selected=selected,
        visits=visits,
        scope="Per-visit catalog and aperture screening. Verify complete mounted assemblies.",
        manufacturing_released=False,
    )
