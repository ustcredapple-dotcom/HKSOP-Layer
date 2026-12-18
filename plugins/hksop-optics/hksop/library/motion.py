"""Screen one mechanical axis from supplied data, independently of storage."""

from fractions import Fraction
from math import isfinite

__all__ = ["evaluate"]

_UNITS = {"yaw": "deg", "pitch": "deg", "translation": "mm"}
_MODES = ("continuous", "indexed")
_MOUNTS = ("board", "post", "side")
_REQUIRED = {"axis", "mode", "mount", "range", "live", "hold"}
_REQUEST = {
    "axis",
    "value",
    "mode",
    "mount",
    "live",
    "base",
    "top",
    "height_mm",
    "stack_mm",
    "accuracy",
}


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _number(value, field):
    if type(value) is float and isfinite(value):
        # Treat JSON decimals as written, not as their binary expansion.
        return Fraction(str(value))
    _check(type(value) in (int, Fraction), f"{field} must be a finite number")
    return Fraction(value)


def _interface(value, field):
    _check(
        isinstance(value, str) and value and value.isprintable() and value.strip() == value,
        f"Invalid {field} interface",
    )


def _validate_common(data, *, nullable=False):
    _check(isinstance(data["axis"], str) and data["axis"] in _UNITS, "Expected one motion axis")
    if "mode" in data:
        _check(data["mode"] in _MODES, "Invalid adjustment mode")
    if "mount" in data:
        _check(data["mount"] in _MOUNTS, "Invalid mounting method")
    if "live" in data:
        _check(type(data["live"]) is bool, "live must be boolean")
    if "top" in data and not (nullable and data["top"] is None):
        _interface(data["top"], "top")
    for key in ("height_mm", "stack_mm", "accuracy"):
        if key in data and not (nullable and data[key] is None):
            _check(_number(data[key], key) >= 0, f"{key} must be nonnegative")


def _validate(spec, requirements):
    _check(isinstance(spec, dict) and _REQUIRED <= spec.keys(), "Incomplete motion specification")
    _check(
        isinstance(requirements, dict) and {"axis", "value"} <= requirements.keys() <= _REQUEST,
        "Expected axis, value and optional motion requirements",
    )
    _validate_common(spec, nullable=True)
    _validate_common(requirements)
    _check(type(spec["hold"]) is bool, "hold must be boolean")
    bounds = spec["range"]
    _check(isinstance(bounds, list) and len(bounds) == 2, "Expected a two-element range")
    lo, hi = (_number(v, "range") for v in bounds)
    _check(lo < hi, "Motion range must increase")
    step = spec.get("step")
    if step is not None:
        step = _number(step, "step")
        _check(step > 0, "step must be positive")
    if "base" in requirements:
        _interface(requirements["base"], "base")
    bases = spec.get("bases")
    if bases is not None:
        _check(isinstance(bases, list), "bases must be a list")
        for base in bases:
            _interface(base, "base")
        _check(len(set(bases)) == len(bases), "Duplicate base interface")
    return lo, hi, step, _number(requirements["value"], "value")


def evaluate(spec, requirements):
    """Check one target in degrees (yaw/pitch) or millimetres (translation).

    Indexed positions start at the declared lower limit. A continuous scale
    does not restrict positions. Only a separate accuracy field documents
    the maximum positioning error, in the same units as the motion.
    """
    lo, hi, step, value = _validate(spec, requirements)
    conflicts, unknown = [], []
    if spec["axis"] != requirements["axis"]:
        conflicts.append("Wrong motion axis")
    elif not lo <= value <= hi:
        conflicts.append("Target outside motion range")
    elif spec["mode"] == "indexed":
        if step is None:
            unknown.append("Index step unavailable")
        elif (value - lo) % step:
            conflicts.append("Target between indexed positions")

    for field in ("mode", "mount"):
        if field in requirements and spec[field] != requirements[field]:
            conflicts.append(f"Incompatible {field}")
    if requirements.get("live") and not spec["live"]:
        conflicts.append("Live adjustment unavailable")
    if "base" in requirements:
        if not spec.get("bases"):
            unknown.append("Base interfaces undocumented")
        elif requirements["base"] not in spec["bases"]:
            conflicts.append("Incompatible base interface")
    if "top" in requirements:
        if spec.get("top") is None:
            unknown.append("Top interface undocumented")
        elif requirements["top"] != spec["top"]:
            conflicts.append("Incompatible top interface")
    for field in ("height_mm", "stack_mm"):
        if field in requirements:
            if spec.get(field) is None:
                unknown.append(f"Missing {field}")
            elif _number(spec[field], field) != _number(requirements[field], field):
                conflicts.append(f"Incompatible {field}")
    if "accuracy" in requirements and spec["axis"] == requirements["axis"]:
        if spec.get("accuracy") is None:
            unknown.append("Scale divisions alone do not establish positioning accuracy")
        elif _number(spec["accuracy"], "accuracy") > _number(requirements["accuracy"], "accuracy"):
            conflicts.append("Insufficient positioning accuracy")

    if spec["hold"]:
        state = "blocked"
        conflicts.insert(0, "Component on hold")
    elif conflicts:
        state = "incompatible"
    elif unknown:
        state = "unknown"
    else:
        state = "candidate"
    return {
        "state": state,
        "reasons": conflicts + unknown,
        "unit": _UNITS[requirements["axis"]],
        "manufacturing_released": False,
    }


def validate(spec):
    """Validate the intrinsic motion data without assuming a user's mounting conditions."""
    _check(isinstance(spec, dict) and _REQUIRED <= spec.keys(), "Incomplete motion specification")
    lo, hi, step, _ = _validate(spec, {"axis": spec["axis"], "value": 0})
    if spec["mode"] == "indexed":
        _check(step is not None and (hi - lo) % step == 0, "Inconsistent indexed range")
    if "settings" in spec:
        _check(spec["mode"] == "indexed" and isinstance(spec["settings"], dict), "Invalid settings")
        _check(len(spec["settings"]) == (hi - lo) / step + 1, "Incomplete settings table")
        for key in spec["settings"]:
            value = Fraction(key)
            _check(lo <= value <= hi and (value - lo) % step == 0, "Invalid index position")
