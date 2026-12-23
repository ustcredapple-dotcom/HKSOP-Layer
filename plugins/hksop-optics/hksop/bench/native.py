"""Emit an ordinary HKSOP graph for the physical visits, including shared input modes."""

import math
from functools import reduce

from hksop.language import core
from hksop.library import mounts

from .intent import add, axis, dot, relative, unit
from .units import heading, kit


def sumof(*terms):
    return reduce(lambda a, b: ["+", a, b], terms)


def direction_mul(v, matrix):
    return [
        sumof(*[["*", x, y] for x, y in zip(row, v, strict=True) if x]) if any(row) else 0
        for row in matrix
    ]


def reflect(k, n):
    projection = sumof(*[["*", x, y] for x, y in zip(n, k, strict=True)])
    return [["-", v, ["*", 2 * x, projection]] for x, v in zip(n, k, strict=True)]


def scalar(x):
    return ["scale", 1, "mm", "1", x]


def mm(x):
    return ["scale", 1, "1", "mm", x]


def matrix(path, previous):
    # Column ray (height, slope), lens followed by drift. The return reuses
    # the complete incident train. A flat mirror changes basis, not q.
    a, b, c, d = previous
    for (key, p), (_, q) in zip(path["visits"], path["visits"][1:]):
        length = math.dist(p, q)
        power = path["powers"].get(key, 0.0)
        c, d = c - power * a, d - power * b
        a, b = a + length * c, b + length * d
    core.check(abs(a * d - b * c - 1) < 1.0e-6, "Singular paraxial transfer")
    return a, b, c, d


def mode(abcd, field, source):
    a, b, c, d = abcd
    x = scalar(source + "." + field + "Re")
    y = scalar(source + "." + field + "Im")
    nr = sumof(["*", a, x], b)
    ni = ["*", a, y]
    dr = sumof(["*", c, x], d)
    di = ["*", c, y]
    den = sumof(["*", dr, dr], ["*", di, di])
    return {
        field + "Re": mm(["/", sumof(["*", nr, dr], ["*", ni, di]), den]),
        field + "Im": mm(["/", ["-", ["*", ni, dr], ["*", nr, di]], den]),
    }


def thin(ray, coords, p, center, incoming, normal, power):
    cos_i = dot(normal, incoming)
    core.check(abs(cos_i) > 1.0e-5, "Grazing powered lens")
    local = add(tuple(x / cos_i for x in incoming), relative(center, p), -power)
    length = math.hypot(*local)
    return [
        ["/", ["-", ["/", k, cos_i], ["*", power, scalar(["-", pos, c])]], length]
        for k, pos, c in zip(ray, coords, center, strict=True)
    ]


def normal_for(model, key, a, b):
    row = model.stations[key]
    if row.get("record"):
        layout = kit(row["record"])["layout"]
        normal = layout.get("opticalFrontNormalDeg")
        if row["kind"] == "pbs":
            normal = layout["pbsDiagonalAngleLocalDeg"] + 90
        if normal is not None:
            yaw = model.boards[row["board"]]["yaw_deg"] + row["yaw_deg"]
            return heading(yaw + float(normal))
    return unit(relative(a, b))


class Graph:
    def __init__(self, doc, model):
        self.raw = doc
        self.model = model
        self.root = {"op": "group", "in": [], "out": [], "children": []}
        self.doc = dict(
            format=core.FORMAT,
            id="BenchWorkingPoint",
            mode="candidate",
            units=dict(doc["units"]),
            vectors={},
            maps=dict(Route=self.root),
            root="Route",
            constraints=[],
            factors={},
            meta=dict(
                scope="Required input modes, thin unfolded optics and nominal ray geometry only"
            ),
        )
        self.vectors = self.doc["vectors"]
        self.feeds = {}
        self.normals = {}
        self.result = {}
        self.relay = {}
        self.log = {}
        self.acoustic = {}
        self.axes = {}
        self.tags = set(doc["vectors"]) | {"Route"}

    def new(self, name):
        while name in self.tags:
            name = "N" + name
        self.tags.add(name)
        return name

    def step(self, inputs, key, terms, note):
        name = self.new("Visit" + str(len(self.root["children"]) + 1))
        self.root["children"].append(name)
        self.doc["maps"][name] = {
            "op": "expr",
            "in": list(dict.fromkeys(inputs)),
            "out": [key],
            "expr": {key + "." + k: x for k, x in terms.items()},
            "note": note,
        }
        self.vectors[key] = {"shared": True}
        return name

    def source(self, path):
        identifier = path["source"]
        if identifier not in self.feeds:
            key = self.new("Feed" + str(len(self.feeds) + 1))
            source = path["visits"][0][1]
            u = axis(source, path["visits"][1][1])
            g = path["goal"]
            values = dict(zip(("x", "y", "z", "kx", "ky", "kz"), (*source, *u), strict=True))
            values["lambda"] = self.raw["vectors"][g.port]["v"]["lambda"]
            if "freqShift" in g.v:
                values["freqShift"] = 0
            for k, q in path["mode_in"].items():
                values[k + "Re"] = q.real
                values[k + "Im"] = q.imag
            self.vectors[key] = dict(
                v=values,
                shared=True,
                note="Required, unmeasured feed at " + identifier[0],
            )
            self.root["in"].append(key)
            self.feeds[identifier] = key
        return self.feeds[identifier]

    def visit(self, path):
        g = path["goal"]
        src = self.source(path)
        parent = path["start"]
        val = self.result[parent] if parent else src
        plane = self.relay.get(parent, (1.0, 0.0, 0.0, 1.0))
        transfer = matrix(path, plane)
        self.relay[g.port] = transfer
        visits = path["visits"]
        records = []
        history = []
        for i, ((key, p), (stop, q)) in enumerate(zip(visits, visits[1:])):
            row = self.model.stations.get(key, {})
            current = [val + "." + k for k in "xyz"]
            k = [val + ".k" + k for k in "xyz"]
            outgoing = axis(p, q)
            incoming = axis(visits[i - 1][1], p) if i else outgoing
            kind = row.get("kind")
            label = "space"
            values = {"lambda": val + ".lambda"}
            if "freqShift" in g.v:
                values["freqShift"] = val + ".freqShift"
            if kind == "mirror" or (kind == "dichroic" and dot(incoming, outgoing) < 1 - 1.0e-8):
                n = self.normals.setdefault(key, normal_for(self.model, key, incoming, outgoing))
                k = reflect(k, n)
                label = "reflection"
            elif kind == "aom":
                shift = self.raw["vectors"][g.port]["v"].get("freqShift", 0)
                angle = math.atan2(
                    incoming[0] * outgoing[1] - incoming[1] * outgoing[0],
                    dot(incoming, outgoing),
                )
                co = math.cos(angle)
                si = math.sin(angle)
                if shift:
                    factor = "RF_" + key
                    self.doc["factors"][factor] = dict(role="fixed", unit="MHz", value=abs(shift))
                    values["freqShift"] = sumof(
                        values["freqShift"], ["*", 1 if shift > 0 else -1, "@" + factor]
                    )
                    k = direction_mul(k, ((co, -si, 0), (si, co, 0), (0, 0, 1)))
                self.acoustic.setdefault(key, {})[g.port] = dict(
                    order_shift_mhz=shift,
                    angle_deg=math.degrees(angle),
                    measured=False,
                    efficiency=None,
                )
                label = "required diffraction" if shift else "zero order"
            elif key in path["powers"]:
                chief = self.axes.setdefault(key, incoming)
                k = thin(
                    k,
                    current,
                    p,
                    row["center_mm"],
                    incoming,
                    chief,
                    path["powers"][key],
                )
                label = "thin lens"
            length = math.dist(p, q)
            result = self.new("Ray" + str(len(self.root["children"]) + 1))
            for a, x, u in zip("xyz", current, k, strict=True):
                values[a] = sumof(x, mm(["*", length, u]))
                values["k" + a] = u
            name = self.step([val], result, values, key + " to " + stop + ". " + label)
            records.append(
                dict(
                    map=name,
                    station=key,
                    ray=path["edges"][i],
                    input_vector=val,
                    operator=label,
                    length_mm=length,
                    output_vector=result,
                )
            )
            history.append(key)
            val = result
        self.result[g.port] = val
        target = self.raw["vectors"][g.port]
        final = {a: ["-", val + "." + a, o] for a, o in zip("xyz", g.offset, strict=True)}
        for field in ("kx", "ky", "kz", "lambda", "freqShift"):
            if field in g.v:
                final[field] = val + "." + field
        for k in g.modes():
            final.update(mode(transfer, k, src))
        self.step(
            [val, src],
            g.port,
            final,
            "Coordinate frame and mode at requested reference",
        )
        self.vectors[g.port].update({k: target[k] for k in ("anchor", "frame") if k in target})
        self.root["out"].append(g.port)
        for field, x in target["v"].items():
            name = g.port + "." + field
            tol = (
                1.0e-5
                if field.startswith("q") or field in ("x", "y", "z")
                else 1.0e-8
                if field.startswith("k")
                else 0
            )
            self.doc["constraints"].append(
                {
                    "use": "target",
                    "lhs": name,
                    "rhs": x,
                    "cmp": "==",
                    "tol": tol,
                    "source": name,
                }
            )
        self.log[g.port] = dict(
            source=src,
            incident=parent,
            mode_matrix=transfer,
            visits=records,
            stations=history + [visits[-1][0]],
            powers_per_mm=path["powers"],
        )

    def build(self, order):
        for path in order:
            self.visit(path)
        core.check(
            set(self.log) == set(self.raw["vectors"]),
            "Not all optical outputs were visited",
        )
        return mounts.exact(dict(document=self.doc)), dict(
            routes=self.log, normals=self.normals, rf=self.acoustic
        )
