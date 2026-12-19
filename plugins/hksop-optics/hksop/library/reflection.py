"""Solve a single horizontal reflection with a cardinal front normal."""

from math import atan2, degrees, dist, hypot, isfinite
from numbers import Real

__all__ = ["solve"]


def _num(x):
    if isinstance(x, bool) or not isinstance(x, Real):
        raise ValueError("expected a finite number")
    try:
        f = float(x)
    except OverflowError as exc:
        raise ValueError("number out of range") from exc
    if not isfinite(f) or (x and not f):
        raise ValueError("number out of range")
    return f


def _vector(data, key, lengths=(3,)):
    row = data.get(key)
    if not isinstance(row, (list, tuple)) or len(row) not in lengths:
        raise ValueError(f"invalid {key} dimensions")
    return [_num(x) for x in row]


def _port(port):
    p, d = _vector(port, "p_mm"), _vector(port, "dir")
    norm = hypot(*d)
    if abs(norm - 1) > 1e-8:
        raise ValueError("dir must be a unit propagation vector")
    if "wavelength_nm" in port and _num(port["wavelength_nm"]) <= 0:
        raise ValueError("wavelength_nm must be positive")
    for name in ("power_mW", "min_power_mW"):
        if name in port and _num(port[name]) < 0:
            raise ValueError(f"{name} must be nonnegative")
    for key, angle in (("az_deg", atan2(d[1], d[0])), ("el_deg", atan2(d[2], hypot(*d[:2])))):
        if key in port and abs((_num(port[key]) - degrees(angle) + 180) % 360 - 180) > 1e-6:
            raise ValueError(f"{key} contradicts dir")
    return p, [x / norm for x in d]


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _unknown(reason):
    return {"state": "unknown", "reason": reason}


def solve(Vin, Vout, C):
    """Intersect forward and backward rays and trace to the plane normal to Vout.dir.

    The result is purely geometric. Power and wavelength only rule out impossible
    requests for an ideal passive mirror. Placement and travel are checked separately.
    """
    if not all(isinstance(row, dict) for row in (Vin, Vout, C)):
        raise ValueError("expected Vin, Vout and C objects")
    p, u = _port(Vin)
    q, v = _port(Vout)
    board = _vector(C, "board_mm", (2, 3))
    if min(board) <= 0:
        raise ValueError("board dimensions must be positive")
    tol = _num(C.get("port_tol_mm", 1e-6))
    angle_tol = _num(C.get("angular_tol_deg", 1e-6))
    height = _num(C.get("nominal_axis_mm", p[2]))
    deviation = _num(C.get("allowed_height_deviation_mm", tol))
    minimum = _num(C.get("min_height_mm", 0))
    if min(tol, angle_tol, deviation, height, minimum) < 0:
        raise ValueError("negative tolerance or height")
    if (
        "wavelength_nm" in Vin
        and "wavelength_nm" in Vout
        and Vin["wavelength_nm"] != Vout["wavelength_nm"]
    ):
        return _unknown("wavelength change requires a different model")
    if (
        "power_mW" in Vin
        and max(Vout.get("min_power_mW", 0), Vout.get("power_mW", 0)) > Vin["power_mW"]
    ):
        return _unknown("output power exceeds incident power")
    if Vout.get("min_power_mW", 0) > Vout.get("power_mW", float("inf")):
        return _unknown("conflicting output power requirements")
    if abs(u[2]) > 1e-12 or abs(v[2]) > 1e-12:
        return _unknown("requires horizontal propagation")

    def inside(a):
        return 0 <= a[0] <= board[0] and 0 <= a[1] <= board[1]

    def valid_height(a):
        return a[2] > 0 and a[2] >= minimum and abs(a[2] - height) <= deviation

    if not inside(p) or not inside(q):
        return _unknown("port outside board")
    det = _cross(u, v)
    if abs(det) < 1e-12:
        return _unknown("parallel rays do not determine a unique reflection")
    delta = [b - a for a, b in zip(p, q)]
    # p + t*u = q - s*v in the board plane.
    t, s = _cross(delta, v) / det, _cross(u, delta) / det
    if not (isfinite(t) and isfinite(s) and min(t, s) > 0):
        return _unknown("no forward ray intersection")
    point = [a + t * b for a, b in zip(p, u)]
    if not inside(point):
        return _unknown("reflection outside board")

    if not all(map(valid_height, (p, point, q))):
        return _unknown("optical height outside limits")

    axis = max((0, 1), key=lambda i: abs(v[i] - u[i]))
    n = [0, 0, 0]
    n[axis] = 1 if v[axis] > u[axis] else -1
    incidence = _dot(u, n)
    reflected = [x - 2 * incidence * y for x, y in zip(u, n)]
    projection = _dot(reflected, v)
    if incidence >= 0 or _dot(n, v) <= 0 or projection <= 0:
        return _unknown("no forward cardinal reflection")
    angle = degrees(2 * atan2(dist(reflected, v), hypot(*(x + y for x, y in zip(reflected, v)))))
    if angle > angle_tol:
        return _unknown("cardinal normal exceeds angular tolerance")
    length = _dot([b - a for a, b in zip(point, q)], v) / projection
    landing = [x + length * y for x, y in zip(point, reflected)]
    error = dist(landing, q)
    if (
        length <= 0
        or not isfinite(error)
        or error > tol
        or not inside(landing)
        or not valid_height(landing)
    ):
        return _unknown("reflected ray misses the requested output port")
    return dict(
        state="candidate",
        point_mm=point,
        normal=n,
        normal_az_deg=degrees(atan2(n[1], n[0])) % 360,
        reflected_dir=reflected,
        landing_mm=landing,
        landing_error_mm=error,
        angular_error_deg=angle,
    )
