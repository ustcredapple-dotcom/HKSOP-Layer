"""One selected AOM order on one calibrated RF-frequency / drive-power cell."""

from fractions import Fraction as Q
from math import isfinite

from hksop.language.core import Unknown, check, ident, label, number

_FIELDS = {"lambda", "power", "freqShift", "dx", "da", "dh", "db"}
_CALIBRATION = {
    "source",
    "wavelength_nm",
    "rf_mhz",
    "drive_w",
    "eta",
    "reference_mhz",
    "slope_urad_per_mhz",
}


def _present(x):
    if x is None or x == "*":
        raise Unknown("missing AOM calibration data")
    return x


def _scalar(x):
    # Python callers may supply decimal calibration samples directly.
    if type(x) is float and isfinite(x):
        return Q(str(x))
    return number(_present(x))


def _pair(values):
    check(isinstance(_present(values), list) and len(values) == 2, "expected two AOM samples")
    return [_scalar(v) for v in values]


def _cell(raw):
    check(isinstance(_present(raw), dict), "expected AOM calibration")
    check(raw.keys() <= _CALIBRATION, "unrecognized AOM calibration field")
    if raw.keys() != _CALIBRATION:
        raise Unknown("incomplete AOM calibration")
    label(_present(raw["source"]))
    wave = _scalar(raw["wavelength_nm"])
    check(wave > 0, "invalid AOM wavelength")
    rf = _pair(raw["rf_mhz"])
    drive = _pair(raw["drive_w"])
    check(0 < rf[0] < rf[1], "expected increasing positive RF frequencies")
    check(0 <= drive[0] < drive[1], "expected increasing nonnegative RF drive powers")
    reference = _scalar(raw["reference_mhz"])
    check(rf[0] <= reference <= rf[1], "AOM reference outside calibrated frequencies")
    slope = _pair(raw["slope_urad_per_mhz"])
    rows = _present(raw["eta"])
    check(isinstance(rows, list) and len(rows) == 2, "expected two AOM efficiency rows")
    eta = [_pair(row) for row in rows]
    check(all(0 <= x <= 1 for row in eta for x in row), "invalid selected-order efficiency")
    return dict(wave=wave, rf=rf, drive=drive, reference=reference, slope=slope, eta=eta)


def _factor(ref, unit, bounds, factors, working_point):
    check(isinstance(ref, str) and ref.startswith("@"), "AOM RF and drive require factor IDs")
    key = ident(ref[1:])
    if factors is None:
        return
    f = factors.get(key)
    check(isinstance(f, dict) and f.get("unit") == unit, f"{ref} must be in {unit}")
    check(f.get("role") in ("fixed", "control"), f"{ref} must be fixed or controlled")
    value = f.get("value")
    domain = [value] if f["role"] == "fixed" else f.get("choices") or f.get("range")
    if not domain or (working_point and value in (None, "*")):
        raise Unknown("missing AOM setting or domain " + ref)
    if value not in (None, "*") and not bounds[0] <= number(value) <= bounds[1]:
        raise Unknown("AOM calibration does not cover " + ref)
    for x in domain:
        if x in (None, "*") or not bounds[0] <= number(x) <= bounds[1]:
            raise Unknown("AOM calibration does not cover " + ref)


def validate(p, factors=None, *, working_point=False):
    """Check the complete allowed domain, even when evaluating a single point."""
    check(_FIELDS <= set(p["fields"]), "incomplete AOM beam fields")
    check("eta" not in p, "AOM RF efficiency comes from its calibration")
    ident(p["device"])
    check(number(p["order"]) in (-1, 1), "AOM RF order must be +1 or -1")
    cell = _cell(p.get("calibration"))
    _factor(p["rf"], "MHz", cell["rf"], factors, working_point)
    _factor(p["drive"], "W", cell["drive"], factors, working_point)
    check(p["rf"] != p["drive"], "AOM frequency and drive must be distinct factors")
    return cell


def _coordinate(ref, unit, bounds):
    lo, hi = bounds
    return ["scale", 1 / (hi - lo), unit, "1", ["-", ref, lo]]


def propagate(beam, p, cell):
    """Update signed frequency and pointing, returning the dimensionless efficiency."""
    order, rf = p["order"], p["rf"]
    beam["freqShift"] = ["+", beam["freqShift"], ["*", order, rf]]
    for field, slope in zip(("da", "db"), cell["slope"], strict=True):
        correction = ["scale", order * slope, "MHz", "urad", ["-", rf, cell["reference"]]]
        beam[field] = ["+", beam[field], correction]

    # Frequency indexes rows, drive indexes columns. Expand the bilinear
    # interpolant as a polynomial so the same law covers the entire rectangle.
    x = _coordinate(rf, "MHz", cell["rf"])
    y = _coordinate(p["drive"], "W", cell["drive"])
    (a, b), (c, d) = cell["eta"]
    low = ["+", a, ["*", b - a, y]]
    delta = ["+", c - a, ["*", d - c - b + a, y]]
    return ["+", low, ["*", x, delta]]
