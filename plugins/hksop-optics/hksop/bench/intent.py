"""Interpret the supplied contract. Never infer a measurement from a target value."""

import math
from dataclasses import dataclass
from typing import NamedTuple

from hksop.language import core

EPS = 1e-7
BASE = dict(x="mm", y="mm", z="mm", kx="1", ky="1", kz="1", **{"lambda": "nm"})
GAUSSIAN = (("qRe", "qIm"), ("qTRe", "qTIm"), ("qSRe", "qSIm"))
UNITS = {**BASE, **{k: "mm" for pair in GAUSSIAN for k in pair}, "freqShift": "MHz"}


def add(a, b, factor=1):
    return tuple(x + factor * y for x, y in zip(a, b, strict=True))


def dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def unit(a):
    size = math.hypot(*a)
    core.check(size > 1e-9, "Zero-length direction")
    return tuple(v / size for v in a)


def relative(a, b):
    return add(b, a, -1)


def axis(a, b):
    return unit(relative(a, b))


def scale(a, m):
    return tuple(x * m for x in a)


def reflect(u, n):
    return add(u, n, -2 * dot(u, n))


def turn(a):
    return (-a[1], a[0], 0.0)


def angle(u):
    return math.degrees(math.atan2(u[1], u[0]))


def numeric(x):
    value = float(core.number(x))
    core.check(math.isfinite(value), "Non-finite design parameter")
    return value


def triple(x):
    core.check(isinstance(x, list) and len(x) == 3, "Expected XYZ in mm")
    return tuple(numeric(a) for a in x)


class Goal(NamedTuple):
    port: str
    point: tuple
    k: tuple
    offset: tuple
    v: dict
    role: str
    anchor: str

    @property
    def wavelength(self):
        return self.v["lambda"]

    def modes(self):
        return {
            a.removesuffix("Re"): complex(self.v[a], self.v[b]) for a, b in GAUSSIAN if a in self.v
        }


@dataclass
class Bundle:
    legs: list
    returns: dict

    @property
    def chief(self):
        return self.legs[0]


ZERO = (0.0, 0.0, 0.0)


def goals(doc):
    core.validate(doc)
    root = doc["maps"][doc["root"]]
    core.check(
        doc["mode"] == "intent" and root["op"] == "unknown" and not root["in"] and root["out"],
        "Expected an output-only intent with an unknown input system",
    )
    core.check(
        not (doc.get("constraints") or doc.get("factors")),
        "External controls and constraints require an explicit graph",
    )
    core.check(
        len(set(root["out"])) == len(root["out"]) and set(root["out"]) == set(doc["vectors"]),
        "Every vector must be a distinct output",
    )
    meta = doc.get("meta", {})
    origin = meta.get("sample_origin_table_mm")
    origin = triple(origin) if origin is not None else None
    frames = meta.get("frame_origins_mm", {})
    core.check(isinstance(frames, dict), "Expected translation-only frame origins")
    result = []
    for port in root["out"]:
        row = doc["vectors"][port]
        v = row.get("v", {})
        core.check(
            BASE.keys() <= v.keys() <= UNITS.keys(),
            "Missing or unsupported physical field at " + port,
        )
        core.check(
            all(doc["units"].get(k) == UNITS[k] for k in v),
            "Incorrect units at " + port,
        )
        value = {k: numeric(f) for k, f in v.items()}
        core.check(value["lambda"] > 0, "Non-positive wavelength at " + port)
        for a, b in GAUSSIAN:
            core.check(
                (a in v) == (b in v) and (a not in v or value[b] > 0),
                "Invalid Gaussian mode at " + port,
            )
        core.check(
            ("qTRe" in v) == ("qSRe" in v) and not ("qRe" in v and "qTRe" in v),
            "Ambiguous Gaussian axes at " + port,
        )
        frame = row.get("frame", "world")
        if frame == "sample":
            offset = origin
        elif frame in ("world", "table") or frame.endswith("_SW_top_ENU_mm"):
            offset = ZERO
        else:
            offset = triple(frames[frame]) if frame in frames else None
        core.check(offset is not None, "Unresolved frame at " + port)
        p = add(tuple(value[k] for k in "xyz"), offset)
        k = tuple(value["k" + a] for a in "xyz")
        core.check(abs(math.hypot(*k) - 1) < EPS, "Non-unit direction at " + port)
        anchor = row.get("anchor", "")
        role = (
            "receive"
            if anchor in ("front_flange", "trace_stop", "image_plane", "sensor")
            else "deliver"
        )
        if port.lower().endswith(("_ret", "_return")):
            role = "return"
        role = meta.get("port_roles", {}).get(port, role)
        core.check(
            role in ("receive", "deliver", "return"),
            "Specify deliver, receive or return for " + port,
        )
        result.append(Goal(port, p, unit(k), offset, value, role, anchor))
    return result, origin


def cluster(items):
    """Share only nearby, co-directed outputs. Identify a double pass by geometry and colour."""
    bundles = []
    for g in items:
        if g.role == "return":
            continue
        for b in bundles:
            if all(
                v.role == g.role
                and v.anchor == g.anchor
                and math.dist(v.point, g.point) < 4
                and math.dist(v.k, g.k) < 0.01
                and (
                    v.wavelength != g.wavelength
                    or v.v.get("freqShift", 0) != g.v.get("freqShift", 0)
                )
                for v in b.legs
            ):
                b.legs.append(g)
                break
        else:
            bundles.append(Bundle([g], {}))
    for b in bundles:
        # Align the common incident beam with zero order. A deflected beam
        # must acquire a real angle at its own modulator.
        b.legs.sort(
            key=lambda g: (
                "freqShift" not in g.v,
                abs(g.v.get("freqShift", 0)),
                g.wavelength,
                g.port,
            )
        )
        core.check(
            len({g.wavelength for g in b.legs}) <= 2,
            "Add a combiner tree for more than two colours",
        )
    for g in items:
        if g.role != "return":
            continue
        pairs = [
            (b, p)
            for b in bundles
            for p in b.legs
            if p.role == "deliver"
            and p.wavelength == g.wavelength
            and p.v.get("freqShift", 0) == g.v.get("freqShift", 0)
            and math.dist(p.point, g.point) < 2
            and dot(p.k, g.k) < -0.9999
        ]
        core.check(len(pairs) == 1, "Need one unambiguous, opposite incident ray at " + g.port)
        b, p = pairs[0]
        core.check(p.port not in b.returns, "More than one return for " + p.port)
        b.returns[p.port] = g
    return bundles
