"""Add the optical domain and aperture checks to a Language working point."""

from hksop_language.point import evaluate as evaluate_point

from hksop.engine import entrance
from hksop.engine.pipeline import validate_rf_maps
from hksop.language import core
from hksop.library import models


def evaluate(doc):
    core.validate(doc, resolved=True)
    validate_rf_maps(doc)
    fs = doc.get("factors", {})
    bindings = doc.get("meta", {}).get("resolution", {}).get("bindings", {})
    optical = set()
    for k, binding in bindings.items():
        if binding["op"] in models.OPS:
            stage = dict(doc["maps"][k], **binding)
            models.validate_params(stage, fs)
            optical.update(stage["in"] + stage["out"])

    result = evaluate_point(doc)
    states, rows = result["vectors"], result["comparisons"]
    for v in optical:
        models.validate_state(states[v])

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
    result.update(
        apertures=checks,
        aperture_state=aperture_state,
        inside_domain_and_windows=all(
            x["satisfied"] for x in rows if x["use"] in ("window", "domain")
        ),
        manufacturing_released=False,
    )
    return result
