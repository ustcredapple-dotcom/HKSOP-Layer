"""Control requirements on existing vector components, independent of any device."""

from hksop.language import core

FORMAT = "HKSOP-Tuning/1"


def _components(doc, values):
    core.check(isinstance(values, dict), "expected a component dictionary")
    for name in values:
        core.check(isinstance(name, str) and name.count(".") == 1, "expected port.component")
        port, field = name.split(".")
        core.check(port in doc["vectors"] and field in doc["units"], f"unknown quantity {name}")
        if isinstance(doc["units"][field], dict):
            raise core.Unknown("tuning does not unwrap periodic fields: " + name)


def _ranges(doc, values):
    _components(doc, values)
    for name, span in values.items():
        core.check(isinstance(span, list) and len(span) == 2, "expected [low, high] for " + name)
        core.check(core.number(span[0]) <= core.number(span[1]), "reversed range for " + name)


def validate(doc, targets, request):
    """Return the ordered observation set. All quantities inherit graph units."""
    core.keys(request, "format", "ranges hold stages")
    core.check(request["format"] == FORMAT, "unsupported tuning format")
    core.check(
        isinstance(targets, list) and all(isinstance(t, str) for t in targets), "expected targets"
    )
    fields = dict.fromkeys(targets)
    core.check(len(fields) == len(targets), "repeated target")
    _components(doc, fields)
    for key in ("ranges", "hold"):
        rows = request.get(key, {})
        _ranges(doc, rows)
        fields.update(rows)
    stages = request.get("stages", [])
    core.check(isinstance(stages, list) and len(stages) <= 64, "expected up to 64 stages")
    names = set()
    for stage in stages:
        core.keys(stage, "name targets", "tolerance")
        name = core.label(stage["name"])
        core.check(name not in names, "repeated stage")
        names.add(name)
        values, tol = stage["targets"], stage.get("tolerance", {})
        _components(doc, values)
        core.check(
            values and isinstance(tol, dict) and tol.keys() <= values.keys(), "invalid stage"
        )
        for key, val in values.items():
            core.number(val)
            core.check(core.number(tol.get(key, 0)) >= 0, "negative tolerance")
        fields.update(values)
    core.check(0 < len(fields) <= 128, "select 1–128 components")
    return list(fields)
