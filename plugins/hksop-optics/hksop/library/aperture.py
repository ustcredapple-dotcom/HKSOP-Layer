"""Circular Gaussian aperture screening at a single optical surface.

The reference plane is normal to the local beam. Inscribing a centered disc
in the projected opening gives a conservative *power* loss bound. This says
nothing about the rest of a mount, aberrations, or downstream diffraction.
"""

from math import cos, exp, hypot, isfinite, log, nextafter, pi, radians, sin, sqrt, ulp
from numbers import Real

from hksop.language import core

__all__ = ["radius_mm", "factor", "check"]

_MIN_FACTOR = 1.5


def _number(value, field):
    if value is None or value == "*":
        raise core.Unknown(f"Missing {field}")
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"Expected a real number for {field}")
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError(f"Out of range: {field}") from exc
    if not isfinite(result) or (value and not result):
        raise ValueError(f"Out of range: {field}")
    return result


def radius_mm(vector) -> float:
    """Local 1/e² intensity radius in air from q in mm and wavelength in nm."""
    if vector is None:
        raise core.Unknown("Missing beam vector")
    if not isinstance(vector, dict):
        raise ValueError("Expected a local beam vector")
    x, y, wave = (_number(vector.get(k), k) for k in ("qRe", "qIm", "lambda"))
    if y <= 0 or wave <= 0:
        raise ValueError("Expected positive qIm and wavelength")
    # w² = (lambda / pi) * |q|² / Im(q). Convert sqrt(nm/mm) to 1e-3.
    w = hypot(x, y) / sqrt(y) * (sqrt(wave) * 1e-3 / sqrt(pi))
    if not isfinite(w) or w <= 0:
        raise ValueError("Gaussian radius outside numeric range")
    return w


def factor(max_loss=None) -> float:
    """Minimum radius multiple. An optional power-loss fraction may tighten it."""
    if max_loss is None:
        return _MIN_FACTOR
    limit = _number(max_loss, "max_loss")
    if not 0 < limit <= 1:
        raise ValueError("Expected max_loss in (0, 1]")
    k = max(_MIN_FACTOR, sqrt(-log(limit) / 2))
    # Round outward when the logarithm rounds the required ratio down.
    while exp(-2 * k * k) > limit:
        k = nextafter(k, float("inf"))
    return k


def check(radius_mm, clear_mm, incidence_deg=0, offset_mm=0, max_loss=None) -> dict:
    """Check one circular clear diameter against one local 1/e² beam radius.

    Incidence is measured from the surface normal. Offset is a conservative
    radial displacement already in the beam-normal plane. projected_clear_mm
    is the projected minor diameter before decentering. margin_mm is signed
    radial clearance after decentering and applying the governing multiple.
    required_clear_mm is the diameter threshold in the original surface plane.
    Equality at 1.5 w fails even when a looser loss limit was requested.
    """
    result = dict(
        state="unknown",
        radius_mm=None,
        clear_mm=None,
        projected_clear_mm=None,
        incidence_deg=None,
        offset_mm=None,
        required_clear_mm=None,
        effective_radius_mm=None,
        margin_mm=None,
        loss_upper_bound=None,
        factor=None,
        max_loss=None,
        manufacturing_released=False,
    )
    missing = []
    for key, value in (
        ("radius_mm", radius_mm),
        ("clear_mm", clear_mm),
        ("incidence_deg", incidence_deg),
        ("offset_mm", offset_mm),
        ("max_loss", max_loss),
    ):
        if key == "max_loss" and value is None:
            continue
        try:
            result[key] = _number(value, key)
        except core.Unknown:
            missing.append(key)
    if missing:
        return dict(result, reason="Missing " + ", ".join(missing))

    w, diameter = result["radius_mm"], result["clear_mm"]
    angle, offset = result["incidence_deg"], result["offset_mm"]
    limit = result["max_loss"]
    if w <= 0 or diameter < 0 or offset < 0 or not 0 <= angle <= 90:
        raise ValueError("Expected w > 0, nonnegative diameter and offset, incidence in [0, 90]")

    k = factor(limit)
    # Use the complement near grazing incidence. Handle the exact half projection
    # without the positive rounding error in cos(pi / 3).
    cosine = cos(radians(angle)) if angle <= 45 else sin(radians(90 - angle))
    if angle == 60:
        cosine = 0.5
    projected = diameter * cosine
    available = projected / 2 - offset
    required = k * w
    threshold = 2 * (required + offset) / cosine if cosine else None
    if not isfinite(required) or (threshold is not None and not isfinite(threshold)):
        raise ValueError("Aperture requirement outside numeric range")

    # Negative available clearance cannot bound any positive centered disc.
    ratio = max(0.0, available) / w
    loss = max(nextafter(0.0, 1.0), exp(-2 * ratio * ratio))
    # Strict geometric gate. Scale the round-off guard to the operands before
    # subtraction, so a nearly cancelling offset cannot manufacture clearance.
    # A tiny angular rounding error is amplified relative to the projected
    # radius at grazing incidence. Bound it in absolute length units too.
    guard = max(
        8 * ulp(max(projected / 2, offset, _MIN_FACTOR * w)),
        2 * ulp(radians(angle)) * diameter,
    )
    geometry_ok = available - _MIN_FACTOR * w > guard
    loss_ok = limit is None or loss <= limit
    margin = available - required
    if not geometry_ok and abs(margin) <= guard:
        margin = 0.0
    result.update(
        state="pass" if geometry_ok and loss_ok else "fail",
        projected_clear_mm=projected,
        required_clear_mm=threshold,
        effective_radius_mm=max(0.0, available),
        factor=k,
        margin_mm=margin,
        loss_upper_bound=loss,
    )
    if not geometry_ok:
        result["reason"] = "Projected radial clearance must exceed 1.5 beam radii"
    elif not loss_ok:
        result["reason"] = "Gaussian clipping bound exceeds max_loss"
    return result
