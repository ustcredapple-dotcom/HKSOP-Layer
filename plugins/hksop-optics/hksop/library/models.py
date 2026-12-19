"""Optical maps for the HKSOP expression graph.

Coordinates describe deviations from each nominal ray in its unrolled local
frame. Stokes components carry power. Two-port power maps emit transmitted
power first and reflected power second.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from fractions import Fraction as Q
from math import hypot, isfinite

from hksop.language.core import PI, Unknown, ids
from hksop.library import aom, kits

ID = "bench@1"
UNITS = {
    "power": "mW",
    "s1": "mW",
    "s2": "mW",
    "s3": "mW",
    "dx": "um",
    "da": "urad",
    "dh": "um",
    "db": "urad",
    "qRe": "mm",
    "qIm": "mm",
    "lambda": "nm",
    "freqShift": "MHz",
}
_STOKES = ("power", "s1", "s2", "s3")
_PAIRS = (("dx", "da"), ("dh", "db"), ("qRe", "qIm"))
# Additional mandatory and optional keys, beyond fields and scalar eta.
_KEYS = {
    "kit": (
        {"kit"},
        {
            "step_sha256",
            "reflectance",
            "trim_urad",
            "center_um",
            "beam_radius_um",
            "axis",
            "retardance_deg",
            "hwp",
            "qwp",
            "order",
            "focal",
        },
    ),
    "space": ({"length"}, set()),
    "lens": ({"focal"}, set()),
    "mirror": (set(), {"turn", "tilt", "sign", "sign_y"}),
    "hwp": ({"axis"}, set()),
    "qwp": ({"axis"}, set()),
    "dual": ({"hwp", "qwp"}, {"order"}),
    "pbs": (set(), set()),
    "sampler": ({"reflectance"}, set()),
    "aom": ({"order", "rf"}, set()),
    "aom_rf": ({"device", "order", "rf", "drive"}, {"calibration"}),
    "coupler": ({"eta"}, set()),
    "isolator": ({"eta"}, {"axis"}),
}
_PARAM_UNITS = {
    "eta": "1",
    "reflectance": "1",
    "rf": "MHz",
    "length": "mm",
    "focal": "mm",
    "axis": "deg",
    "retardance_deg": "deg",
    "hwp": "deg",
    "qwp": "deg",
}
_REF = re.compile(r"@[A-Za-z_][A-Za-z0-9_]*")


def _require(test, message):
    if not test:
        raise ValueError("bench@1: " + message)


def _fields(fields):
    _require(
        isinstance(fields, list) and fields and all(isinstance(f, str) for f in fields),
        "fields must be a nonempty list of component names",
    )
    names = set(fields)
    _require(
        len(fields) == len(names) and names <= UNITS.keys(),
        "unknown or repeated component in fields",
    )
    if names.intersection(_STOKES[1:]):
        _require(names.issuperset(_STOKES), "polarization requires power, s1, s2, s3 together")
    for x, y in _PAIRS:
        _require((x in names) == (y in names), f"provide {x}, {y} together")
    return names


def _real(value):
    return type(value) in (int, Q) or (type(value) is float and isfinite(value))


def validate_state(values):
    """Validate a single evaluated cross-section, allowing float roundoff."""
    _require(isinstance(values, dict), "expected a component dictionary")
    names = _fields(list(values))
    for k, v in values.items():
        _require(_real(v), f"{k} must be finite")
    for k in ("lambda", "qIm"):
        if k in names:
            _require(values[k] > 0, f"{k} must be positive")
    if "power" in names:
        _require(values["power"] >= 0, "power cannot be negative")
    if "s1" in names:
        p, a, b, c = (values[k] for k in _STOKES)
        if any(type(v) is float for v in (p, a, b, c)):
            valid = hypot(a, b, c) <= p * (1 + 1e-12)
        else:
            valid = a * a + b * b + c * c <= p * p
        _require(valid, "polarized power exceeds total power")


def _value(v, name, unit, factors):
    if type(v) in (int, Q):
        return v
    _require(isinstance(v, str) and _REF.fullmatch(v), f"{name} needs a number or @ID")
    if factors is None:
        return None  # expressions keep this exact global reference
    _require(v[1:] in factors, f"unknown factor {v}")
    f = factors[v[1:]]
    if isinstance(f, dict):
        _require(f.get("unit") == unit, f"{v} must be in {unit}")
        f = f.get("value")
    if f is None or f == "*":
        raise Unknown(f"unresolved {v}")
    _require(_real(f), f"invalid {v}")
    return f


def _turns(terms, factors, *, references_only=False):
    """Return signed local responses. A given axis cannot count an ID twice."""
    _require(isinstance(terms, list), "turn and tilt must be lists")
    seen = set()
    for t in terms:
        if isinstance(t, dict):
            _require(set(t) in ({"factor"}, {"factor", "gain"}), "bad mirror response")
            ref, g = t["factor"], t.get("gain", 1)
        else:
            ref, g = t, 1
        _require(type(g) in (int, Q), "gain must be a rational constant")
        if references_only and not isinstance(ref, str):
            raise ValueError("mirror.turn requires @ID references")
        _value(ref, "mirror angle", "urad", factors)
        if isinstance(ref, str):
            _require(ref not in seen, f"repeated mirror angle {ref}")
            seen.add(ref)
        yield ref, g


def _ports(m, count):
    """Validate one input and distinct output ports for each optical map."""
    ins, outs = m.get("in"), m.get("out")
    if (
        not isinstance(ins, list)
        or len(ins) != 1
        or not isinstance(outs, list)
        or (len(outs) < 2 if count is None else len(outs) != count)
    ):
        raise ValueError(f"Invalid port count for {m.get('op')}")
    ids(ins + outs)
    return ins[0], outs


def validate_params(m, factors=None):
    """Check mapping and literal parameters, optionally resolving @IDs at a point."""
    _require(
        isinstance(m, dict) and isinstance(m.get("op"), str) and m["op"] in OPS,
        "unsupported operation",
    )
    op = m["op"].removeprefix("bench_")
    if op != "kit":
        _ports(m, 2 if op in ("pbs", "sampler") else 1)
    p = m.get("params")
    req, opt = _KEYS[op]
    _require(
        isinstance(p, dict)
        and req | {"fields"} <= p.keys()
        and p.keys() <= req | opt | {"fields", "eta"} | ({"aperture"} if op != "space" else set()),
        f"missing or extra {op} params",
    )
    if "aperture" in p:
        rule = p["aperture"]
        limits = {
            "radius_mm": (0, None),
            "clear_mm": (0, None),
            "incidence_deg": (0, 90),
            "offset_mm": (0, None),
            "max_loss": (0, 1),
        }
        _require(
            isinstance(rule, dict) and rule and rule.keys() <= limits.keys(),
            "Invalid aperture condition",
        )
        for name, val in rule.items():
            lo, hi = limits[name]
            _require(
                type(val) in (int, Q)
                and val >= lo
                and (hi is None or val <= hi)
                and (val > 0 or name in ("offset_mm", "incidence_deg")),
                "Invalid aperture " + name,
            )
    names = _fields(p["fields"])
    if op == "kit":
        row = kits.get(p["kit"])
        _require(
            p.get("step_sha256", row["step_sha256"]) == row["step_sha256"], "Stale kit binding"
        )
        _ports(m, len(row["directions"]))
        _require({"dx", "da", "dh", "db"} <= names, "kit maps need both ray planes")
        _require(
            ("reflectance" in p) == ("power" in names and len(row["directions"]) == 2),
            "supply reflectance only for a two-port power calculation",
        )
        if "center_um" in p:
            v = p["center_um"]
            _require(
                row["family"] == "XYC1" and isinstance(v, list) and len(v) == 2,
                "expected XY aperture center",
            )
            for offset in v:
                _value(offset, "center_um", "um", factors)
        if "trim_urad" in p:
            _require(row["family"] == "LL-UMA1", "no calibrated live trim on this kit")
            _value(p["trim_urad"], "trim_urad", "urad", factors)
        if "beam_radius_um" in p:
            r = p["beam_radius_um"]
            _require(
                type(r) in (int, Q) and r >= 0,
                "invalid nominal beam radius",
            )
        if not row["directions"] or row["normal"] is None:
            _require("eta" not in p, "No throughput for a terminal or bypass")
        family = row["family"]
        optical = p.keys() & {"axis", "retardance_deg", "hwp", "qwp", "order", "focal"}
        if family == "ND" and "power" in names:
            _require("eta" in p, "Supply calibrated ND transmission")
        if family == "PEM" and "s1" in names:
            _require(
                optical == {"axis", "retardance_deg"},
                "PEM requires axis and instantaneous retardance",
            )
        elif family == "WPC2" and "s1" in names:
            _require(
                optical == {"hwp", "qwp", "order"} and p["order"] in ("QWP_HWP", "HWP_QWP"),
                "Specify both plate axes and traversal order",
            )
        elif family == "OBJ-P3":
            _require(
                optical <= {"focal"} and ("qRe" not in names or "focal" in p),
                "Provide objective focal length for q propagation",
            )
        else:
            _require(not optical, "Unsupported optical parameters for this kit")
    if op == "aom_rf":
        return aom.validate(p, factors, working_point=factors is not None)
    for k in p.keys() & _PARAM_UNITS.keys():
        v = _value(p[k], k, _PARAM_UNITS[k], factors)
        if v is None:
            continue
        if k in ("eta", "reflectance"):
            _require(0 <= v <= 1, f"{k} must be in [0,1]")
        elif k == "focal":
            _require(v != 0, "focal cannot be zero")
        elif k in ("length", "rf"):
            _require(v >= 0, f"{k} must be nonnegative")
    if "eta" in p or op == "sampler":
        _require("power" in names, f"{op} throughput requires power")
    if op in ("hwp", "qwp", "dual", "pbs") or "axis" in p:
        _require("s1" in names, f"{op} needs the Stokes vector")
    if op == "dual":
        _require(p.get("order", "QWP_HWP") in ("QWP_HWP", "HWP_QWP"), "invalid plate order")
    if op == "aom":
        _require(type(p["order"]) in (int, Q) and p["order"] in (-1, 0, 1), "invalid AOM order")
        _require("freqShift" in names, "AOM needs freqShift")
        _require("power" not in names or "eta" in p, "AOM needs selected-order efficiency")
    if op == "lens":
        _require(names.intersection(("dx", "dh", "qRe")), "lens requires a ray or q")
    if op == "mirror":
        for key, axis, sign in (("turn", "da", "sign"), ("tilt", "db", "sign_y")):
            s = p.get(sign, 1)
            _require(type(s) in (int, Q) and s in (-1, 1), f"{sign} must be ±1")
            terms = tuple(_turns(p.get(key, []), factors))
            _require(not terms or axis in names, f"{key} requires {axis}")


# Expression constructors deliberately leave @IDs and input references intact.
def _scale(k, src, dst, x):
    return ["scale", k, src, dst, x]


def _angles(axis, multiple):
    # Preserve exact coefficients for cardinal rotations, including negative angles.
    if type(axis) in (int, Q) and (multiple * axis) % 90 == 0:
        i = int(multiple * axis // 90) % 4
        return ((1, 0), (0, 1), (-1, 0), (0, -1))[i]
    a = _scale(PI * multiple / 180, "deg", "rad", axis)
    return ["cos", a], ["sin", a]


def _plate(d, plate, axis):
    a, b, h = (d[k] for k in _STOKES[1:])
    c, s = _angles(axis, 4 if plate == "hwp" else 2)
    if plate == "hwp":
        d["s1"] = ["+", ["*", c, a], ["*", s, b]]
        d["s2"] = ["-", ["*", s, a], ["*", c, b]]
        d["s3"] = ["neg", h]
    else:  # +pi/2 slow-axis phase, s3 = 2 Im(conj(Ep) Es)
        projection = ["+", ["*", c, a], ["*", s, b]]
        d["s1"] = ["+", ["*", c, projection], ["*", s, h]]
        d["s2"] = ["-", ["*", s, projection], ["*", c, h]]
        d["s3"] = ["-", ["*", c, b], ["*", s, a]]


def _retard(d, axis, phase):
    """Rotate the Stokes vector with the same slow-axis sign as the QWP model."""
    a, b, h = (d[k] for k in _STOKES[1:])
    c, s = _angles(axis, 2)
    u, v = _angles(phase, 1)
    along = ["+", ["*", c, a], ["*", s, b]]
    across = ["-", ["*", c, b], ["*", s, a]]
    turned = ["-", ["*", u, across], ["*", v, h]]
    d["s1"] = ["-", ["*", c, along], ["*", s, turned]]
    d["s2"] = ["+", ["*", s, along], ["*", c, turned]]
    d["s3"] = ["+", ["*", v, across], ["*", u, h]]


def _analyze(d, c, s):
    """Ideal linear analyzer projected onto Stokes axis (c,s,0)."""
    projection = ["+", ["*", c, d["s1"]], ["*", s, d["s2"]]]
    p = ["*", Q(1, 2), ["+", d["power"], projection]]
    # Retain the input reference even where the projection coefficient is zero.
    d.update(power=p, s1=["*", c, p], s2=["*", s, p], s3=["*", 0, d["s3"]])


def _ray(d, op, p, *, references_only=False):
    for x, a, sign, turns in (("dx", "da", "sign", "turn"), ("dh", "db", "sign_y", "tilt")):
        if x not in d:
            continue
        if op == "space":
            # 1 mm × 1 µrad = 1/1000 µm.
            length = p["length"]
            if isinstance(length, str):
                drift = ["*", _scale(1, "mm", "1", length), _scale(Q(1, 1000), "urad", "um", d[a])]
            else:
                drift = _scale(Q(length) / 1000, "urad", "um", d[a])
            d[x] = ["+", d[x], drift]
        elif op == "lens":
            focal = p["focal"]
            if isinstance(focal, str):
                slope = ["/", _scale(1000, "um", "urad", d[x]), _scale(1, "mm", "1", focal)]
                d[a] = ["-", d[a], slope]
            else:
                d[a] = ["+", d[a], _scale(-1000 / Q(focal), "um", "urad", d[x])]
        elif op == "mirror":
            d[x] = ["*", p.get(sign, 1), d[x]]
            d[a] = ["*", p.get(sign, 1), d[a]]
            for ref, gain in _turns(p.get(turns, []), None, references_only=references_only):
                d[a] = ["+", d[a], ["*", 2 * gain, ref]]
    if "qRe" not in d:
        return
    if op == "space":
        d["qRe"] = ["+", d["qRe"], p["length"]]
    elif op == "lens":
        # q' = q/(1-q/f). Use real dimensionless factors x/f and y/f.
        x, y = d["qRe"], d["qIm"]
        f = _scale(1, "mm", "mm", p["focal"])
        b = ["/", y, f]
        a = ["-", 1, ["/", x, f]]
        den = ["+", ["*", a, a], ["*", b, b]]
        d["qRe"] = ["/", ["-", ["*", x, a], ["*", y, b]], den]
        d["qIm"] = ["/", y, den]


def emit(m):
    """Translate one mapping; two-port order is always transmitted, reflected."""
    calibration = validate_params(m)
    op, p = m["op"].removeprefix("bench_"), m["params"]
    src = m["in"][0]
    result = {}
    kit = kits.get(p["kit"]) if op == "kit" else None
    for index, port in enumerate(m["out"]):
        d = {k: src + "." + k for k in p["fields"]}
        eta = p.get("eta", 1)
        if kit is not None:
            if kit["family"] == "PEM" and "s1" in d:
                _retard(d, p["axis"], p["retardance_deg"])
            elif kit["family"] == "WPC2" and "s1" in d:
                for plate in p["order"].lower().split("_"):
                    _plate(d, plate, p[plate])
            elif kit["family"] == "OBJ-P3" and "focal" in p:
                _ray(d, "lens", p)
            # Deviations are relative to the nominal unrolled axis of each output.
            # The installed yaw already determines that axis. Only the incremental
            # mechanical trim changes the reflected slope.
            if list(kit["directions"])[index] == "R" and "trim_urad" in p:
                d["da"] = ["+", d["da"], ["*", 2, p["trim_urad"]]]
        elif op in ("space", "mirror", "lens"):
            _ray(d, op, p)
        elif op in ("hwp", "qwp"):
            _plate(d, op, p["axis"])
        elif op == "dual":
            for plate in p.get("order", "QWP_HWP").lower().split("_"):
                _plate(d, plate, p[plate])
        elif op == "pbs":
            _analyze(d, 1 if index == 0 else -1, 0)
        elif op == "isolator" and "axis" in p:
            _analyze(d, *_angles(p["axis"], 2))
        elif op == "aom":
            d["freqShift"] = ["+", d["freqShift"], ["*", p["order"], p["rf"]]]
        elif op == "aom_rf":
            eta = aom.propagate(d, p, calibration)
        if "power" in d:
            if op == "sampler" or (kit and len(kit["directions"]) == 2):
                r = p["reflectance"]
                eta = ["*", eta, (r if index else ["-", 1, r])]
            if eta != 1:
                for k in _STOKES:
                    if k in d:
                        d[k] = ["*", eta, d[k]]
        for k, expr in d.items():
            result[port + "." + k] = expr
    return result


emit.preserve_fields = True
OPS = {"bench_" + name: emit for name in _KEYS}


def _native_ray(m):
    """Single-plane paraxial maps with explicit coordinate signs at splits."""
    op = m["op"]
    src, outputs = _ports(m, None if op == "split" else 1)
    p = m.get("params", {})
    if not isinstance(p, dict):
        raise ValueError("Expected a ray parameter dictionary")
    ray = {"dx": src + ".dx", "da": src + ".da"}

    def sign(value):
        if type(value) not in (int, Q) or value not in (-1, 1):
            raise ValueError("Expected a coordinate sign of +1 or -1")
        return int(value)

    if op == "split":
        # Only geometrical channels. Power splitting needs a two-port bench map.
        signs = p.get("signs")
        if set(p) != {"signs"} or not isinstance(signs, list) or len(signs) != len(outputs):
            raise ValueError("Each split output needs its own sign")
        return {
            dst + "." + field: ["*", sign(s), ref]
            for dst, s in zip(outputs, signs)
            for field, ref in ray.items()
        }

    if op == "space" and set(p) == {"length"}:
        if type(p["length"]) not in (int, Q) or p["length"] < 0:
            raise ValueError("Expected a nonnegative length in mm")
    elif op == "lens" and set(p) == {"focal"}:
        if type(p["focal"]) not in (int, Q) or not p["focal"]:
            raise ValueError("Expected a nonzero focal length in mm")
    elif op == "mirror" and set(p) in ({"turn"}, {"turn", "sign"}):
        sign(p.get("sign", 1))
    elif op != "identity" or "params" in m:
        raise ValueError(f"Invalid ray operation or parameters for {op}")
    _ray(ray, op, p, references_only=True)
    return {outputs[0] + "." + field: ref for field, ref in ray.items()}


def _azimuth(m):
    """Use unwrapped angles for propagation. The comparison period is 180°."""
    src, (dst,) = _ports(m, 1)
    p = m.get("params")
    if m["op"] != "hwp" or not isinstance(p, dict) or set(p) != {"axis"}:
        raise ValueError("hwp needs the fast-axis angle in degrees")
    _value(p["axis"], "axis", "deg", None)
    return {dst + ".phi": ["-", ["*", 2, p["axis"]], src + ".phi"]}


def _gaussian(m):
    """Homogeneous propagation of q = qRe + i qIm in millimeters."""
    src, (dst,) = _ports(m, 1)
    p = m.get("params")
    if (
        m["op"] != "q_space"
        or not isinstance(p, dict)
        or set(p) != {"length"}
        or type(p["length"]) not in (int, Q)
        or p["length"] < 0
    ):
        raise ValueError("q_space needs a nonnegative length in mm")
    q = {"qRe": src + ".qRe", "qIm": src + ".qIm"}
    _ray(q, "space", p)
    return {dst + "." + field: expr for field, expr in q.items()}


@dataclass(frozen=True, slots=True)
class Model:
    """A named set of optical mapping laws and their field conventions."""

    ID: str
    UNITS: dict[str, str]
    OPS: dict[str, Callable]
    PERIODS: dict[str, dict] = field(default_factory=dict)


for _operator in (_native_ray, _gaussian, _azimuth):
    _operator.preserve_fields = True

MODELS = {
    model.ID: model
    for model in (
        Model(
            "ray1@2",
            {"dx": "um", "da": "urad"},
            {k: _native_ray for k in ("space", "lens", "mirror", "split", "identity")},
        ),
        Model(
            "polarization@2",
            {"phi": "deg"},
            {"hwp": _azimuth},
            {"phi": {"unit": "deg", "period": 180}},
        ),
        Model("gaussian@1", {"qRe": "mm", "qIm": "mm"}, {"q_space": _gaussian}),
        Model(ID, UNITS, OPS),
    )
}
