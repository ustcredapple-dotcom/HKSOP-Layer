"""Planar placement and fiber fan-out. All distances are in millimetres.

Geometry is checked against declared envelopes. Discrete searches can prove
infeasibility over their specified domain, whereas sampling can only find a fit.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from html import escape
from itertools import product
from math import atan2, ceil, cos, degrees, dist, floor, isfinite, log10, radians, sin
from numbers import Real

from hksop.language import core

EPS = 1e-7
SCOPE = (
    "2D beam paths and rectangular envelopes. Mounting, clear apertures and 3D fit require review."
)


class Underdetermined(ValueError):
    """Valid station intent without enough geometric information for placement."""


def _fields(obj, required, optional=""):
    if not isinstance(obj, dict):
        raise ValueError("expected an object")
    missing = set(required.split()) - obj.keys()
    extra = obj.keys() - set((required + " " + optional).split())
    if missing or extra:
        raise ValueError(f"missing fields {missing}, unexpected fields {extra}")


def _items(values, name, *, empty=True):
    if not isinstance(values, (list, tuple)) or (not empty and not values):
        raise ValueError(f"{name} requires " + ("an array" if empty else "a nonempty array"))
    return values


def _name(value):
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError("expected a printable nonempty name")
    return value


def _num(value, minimum=None):
    if not isinstance(value, Real) or isinstance(value, bool):
        raise ValueError("expected a finite number")
    try:
        x = float(value)
    except OverflowError as exc:
        raise ValueError("number out of range") from exc
    if not isfinite(x) or (value != 0 and x == 0):
        raise ValueError("number out of range")
    if minimum is not None and x < minimum:
        raise ValueError(f"value below {minimum}")
    return x


def _pair(value, positive=False):
    if len(_items(value, "coordinate pair")) != 2:
        raise ValueError("expected two coordinates or dimensions")
    return [_num(x, EPS if positive else None) for x in value]


def _budget(value):
    if type(value) is not int or value < 1:
        raise ValueError("budget must be a positive integer")
    return value


def _result(board, state, issues, visits=0, parts=(), routes=()):
    return dict(
        scope=SCOPE,
        state=state,
        dimensions=board,
        units="mm",
        parts=list(parts),
        routes=list(routes),
        outputs=[],
        issues=issues,
        evaluated=visits,
        manufacturing_released=False,
    )


def _err(a, b):
    return abs((a - b + 180) % 360 - 180)


def _hits(a, b, box, pad):
    """Clip a finite segment to an axis-aligned box expanded by the beam radius."""
    lo, hi = 0.0, 1.0
    for x, y, c, size in zip(a, b, box["center_mm"], box["size_mm"]):
        r = size / 2 + pad
        if abs(y - x) <= EPS:
            if abs(x - c) > r + EPS:
                return False
        else:
            near, far = sorted(((c - r - x) / (y - x), (c + r - x) / (y - x)))
            lo, hi = max(lo, near), min(hi, far)
            if lo > hi + EPS:
                return False
    return True


def _at(center, offset):
    return [x + y for x, y in zip(center, offset)]


def _nodes(rows, bound=False):
    table, fixed, choices = {}, {}, {}
    angles = "in_angle_deg out_angle_deg turn_deg"
    for row in _items(rows, "nodes", empty=False):
        _fields(row, "id kind", "size_mm center_mm positions_mm ports " + angles)
        key = _name(row["id"])
        if "." in key or key in table:
            raise ValueError("node IDs must be unique and contain no dot")
        if "size_mm" in row:
            size = _pair(row["size_mm"], True)
        elif bound or row["kind"] == "port":
            size = [0, 0]
        else:
            raise ValueError("missing size_mm for " + key)
        node = dict(kind=_name(row["kind"]), size_mm=size, ports={})
        for field in angles.split():
            if field in row:
                node[field] = _num(row[field]) % 360
        ports = row.get("ports", {})
        if not isinstance(ports, dict):
            raise ValueError("ports must be an object")
        for pin, port in ports.items():
            if "." in _name(pin):
                raise ValueError("port names must not contain dots")
            _fields(port, "", "offset_mm angle_deg")
            offset = _pair(port.get("offset_mm", [0, 0]))
            if any(size) and any(abs(x) > d / 2 + EPS for x, d in zip(offset, size)):
                raise ValueError(f"port outside envelope: {key}.{pin}")
            angle = _num(port["angle_deg"]) % 360 if "angle_deg" in port else None
            node["ports"][pin] = offset, angle
        if "center_mm" in row and "positions_mm" in row:
            raise ValueError("choose center_mm or positions_mm")
        if "center_mm" in row:
            fixed[key] = _pair(row["center_mm"])
        if "positions_mm" in row:
            choices[key] = [
                _pair(p) for p in _items(row["positions_mm"], "positions_mm", empty=False)
            ]
        table[key] = node
    return table, fixed, choices


def _endpoint(ref, table):
    key, dot, pin = _name(ref).partition(".")
    if key not in table or (dot and pin not in table[key]["ports"]):
        raise ValueError("unknown node or port: " + ref)
    offset, angle = table[key]["ports"][pin] if dot else ([0, 0], None)
    return key, offset, angle


def _options(row, key, plural, minimum=None):
    if key in row and plural in row:
        raise ValueError(f"choose {key} or {plural}")
    if plural in row:
        return [_num(x, minimum) for x in _items(row[plural], plural, empty=False)]
    if key in row:
        return [_num(row[key], minimum)]
    return []


def _edge(raw, table, index):
    _fields(raw, "from to", "id angle_deg angles_deg length_mm lengths_mm min_mm max_mm radius_mm")
    u, a, ao = _endpoint(raw["from"], table)
    v, b, bi = _endpoint(raw["to"], table)
    if u == v:
        raise ValueError("self route: " + u)
    angles = [a % 360 for a in _options(raw, "angle_deg", "angles_deg")]
    for fixed in (ao, bi, table[u].get("out_angle_deg"), table[v].get("in_angle_deg")):
        if fixed is not None:
            if angles and not any(_err(t, fixed) <= EPS for t in angles):
                raise ValueError(f"port angle mismatch: {u} → {v}")
            angles = [fixed]
    lengths = _options(raw, "length_mm", "lengths_mm", EPS)
    lo = _num(raw.get("min_mm", 0), 0)
    hi = _num(raw["max_mm"], 0) if "max_mm" in raw else float("inf")
    if lo > hi or any(not lo <= length <= hi for length in lengths):
        raise ValueError("invalid route length interval")
    return dict(
        u=u,
        v=v,
        a=a,
        b=b,
        angles=angles,
        lengths=lengths,
        lo=lo,
        hi=hi,
        start=raw["from"],
        end=raw["to"],
        radius=_num(raw.get("radius_mm", 0), 0),
        id=_name(raw.get("id", f"R{index + 1}")),
    )


def _distance(rule, table):
    _fields(rule, "from to distance_mm", "axis tol_mm")
    if any(_name(rule[k]) not in table for k in ("from", "to")):
        raise ValueError("unknown distance endpoint")
    if rule.get("axis") not in (None, "x", "y"):
        raise ValueError("expected a distance axis of x or y")
    return dict(
        rule, distance_mm=_num(rule["distance_mm"], 0), tol_mm=_num(rule.get("tol_mm", 0), 0)
    )


def _audit(board, gap, margin, table, placed, edges, distances, stations):
    """Return the first concrete counterexample. Run on partial and complete layouts."""
    parts = []
    for pid, center in placed.items():
        size = table[pid]["size_mm"]
        if table[pid]["kind"] == "port":
            if any(v < -EPS or v > d + EPS for v, d in zip(center, board)):
                return f"port outside board: {pid}", [], []
            continue
        if pid in stations:
            # Keep any extra clearance explicitly reserved around the optical datum.
            bounds = [
                (min(lo, x - w / 2), max(hi, x + w / 2))
                for (lo, hi), x, w in zip(stations[pid]["bounds_mm"], center, size)
            ]
            center = [(lo + hi) / 2 for lo, hi in bounds]
            size = [hi - lo for lo, hi in bounds]
        if any(
            x < margin + w / 2 - EPS or x > span - margin - w / 2 + EPS
            for x, w, span in zip(center, size, board)
        ):
            return f"outside board: {pid}", [], []
        for other in parts:
            if all(
                abs(x - y) < (w + h) / 2 + gap - EPS
                for x, y, w, h in zip(center, other["center_mm"], size, other["size_mm"])
            ):
                return f"envelope clash: {pid} / {other['id']}", [], []
        parts.append(dict(id=pid, kind=table[pid]["kind"], center_mm=center, size_mm=size))
    for rule in distances:
        u, v = rule["from"], rule["to"]
        if u not in placed or v not in placed:
            continue
        a, b = placed[u], placed[v]
        axis = rule.get("axis")
        d = dist(a, b) if axis is None else abs(a["xy".index(axis)] - b["xy".index(axis)])
        if abs(d - rule["distance_mm"]) > rule["tol_mm"] + EPS:
            return f"distance: {u} / {v}", [], []
    incoming, outgoing, routes = {}, {}, []
    for edge in edges:
        u, v, rid = edge["u"], edge["v"], edge["id"]
        if u not in placed or v not in placed:
            continue
        a, b = _at(placed[u], edge["a"]), _at(placed[v], edge["b"])
        length = dist(a, b)
        if (
            length < EPS
            or not edge["lo"] - EPS <= length <= edge["hi"] + EPS
            or edge["lengths"]
            and not any(abs(length - d) <= EPS for d in edge["lengths"])
        ):
            return f"route length: {rid}", [], []
        angle = degrees(atan2(b[1] - a[1], b[0] - a[0])) % 360
        if edge["angles"] and not any(_err(angle, k) <= EPS for k in edge["angles"]):
            return f"route angle: {rid}", [], []
        radius = edge["radius"]
        # A beam entering normally at the rim has only transverse width.
        reach = [radius * abs(b[i] - a[i]) / length for i in (1, 0)]
        if any(min(x, w - x) < r - EPS for point in (a, b) for x, w, r in zip(point, board, reach)):
            return f"beam outside board: {rid}", [], []
        for part in parts:
            if part["id"] not in (u, v) and _hits(a, b, part, radius):
                return f"beam obstruction: {rid} / {part['id']}", [], []
        incoming.setdefault(v, []).append(angle)
        outgoing.setdefault(u, []).append(angle)
        routes.append(
            {
                "id": rid,
                "from": edge["start"],
                "to": edge["end"],
                "points_mm": [a, b],
                "angle_deg": angle,
                "length_mm": length,
                "radius_mm": radius,
            }
        )
    for pid in sorted(incoming.keys() & outgoing.keys()):
        turn = table[pid].get("turn_deg")
        if turn is not None:
            if any(_err(b - a, turn) > EPS for a in incoming[pid] for b in outgoing[pid]):
                return "turn angle: " + pid, [], []
    # Output coordinates remain physical datums, independent of box asymmetry.
    for key, point in placed.items():
        if table[key]["kind"] == "port":
            parts.append(dict(id=key, kind="port", center_mm=point, size_mm=table[key]["size_mm"]))
    for row in parts:
        if row["id"] in stations:
            row["envelope_center_mm"] = row["center_mm"]
        row["center_mm"] = placed[row["id"]]
    return None, parts, routes


class _Limit(Exception):
    """The next partial assignment would exceed the search budget."""


def _positions(edge, placed, board, step, budget, grids):
    """Generate both forward and reverse placements lazily from an anchored port."""
    u, v = edge["u"], edge["v"]
    source, target, sign = edge["a"], edge["b"], 1
    if u not in placed:
        u, v, source, target, sign = v, u, target, source, -1
    start = _at(placed[u], source)
    angles = edge["angles"] or (0, 90, 180, 270)
    far = min(edge["hi"], dist((0, 0), board))
    low = edge["lo"]

    def lengths():
        if edge["lengths"]:
            yield from edge["lengths"]
            return
        # Include both endpoints. Never allocate a list proportional to board/step.
        for i in range(budget + 1):
            length = low + i * step
            if length >= far:
                break
            if length >= EPS:
                yield length
        if far >= max(low, EPS):
            yield far

    def points():
        if v in grids and not edge["lengths"] and far > low:
            phase, pitch = grids[v]
            for angle in angles:
                t = radians(angle)
                dx, dy = sign * cos(t), sign * sin(t)
                # Enumerate intersections with the nearest family of grid lines.
                k = int(abs(dy) > abs(dx))
                axis = (dx, dy)[k]
                stride = pitch / abs(axis)
                base = (phase[k] + target[k] - start[k]) / axis
                length = base + ceil((max(low, EPS) - base - EPS / 2) / stride) * stride
                for i in range(budget + 1):
                    d = length + i * stride
                    if d > far + EPS:
                        break
                    yield [start[0] - target[0] + dx * d, start[1] - target[1] + dy * d]
            return
        for length in lengths():
            for angle in angles:
                t = radians(angle)
                yield [
                    start[0] - target[0] + sign * length * cos(t),
                    start[1] - target[1] + sign * length * sin(t),
                ]

    sampled = not edge["angles"] or (not edge["lengths"] and far > low)
    return v, points(), sampled


def layout(spec, *, prepare=None):
    """Find one admissible placement or return fail/unknown with counterexamples."""
    _fields(
        spec,
        "board_mm nodes edges",
        "gap_mm margin_mm step_mm budget distances" + (" placement" if prepare else ""),
    )
    board = _pair(spec["board_mm"], True)
    if not isfinite(dist((0, 0), board)):
        raise ValueError("board diagonal exceeds numeric range")
    gap = _num(spec.get("gap_mm", 1), 0)
    margin = _num(spec.get("margin_mm", 0), 0)
    step = _num(spec.get("step_mm", 12.5), EPS)
    budget = _budget(spec.get("budget", 4096))
    table, placed, domains = _nodes(spec["nodes"], "placement" in spec)
    check, grids = None, {}
    if "placement" in spec:
        check, centers, grids = prepare(spec["placement"], table, board)
        for k, center in centers.items():
            if k not in domains:
                placed.setdefault(k, center)
    edges = [_edge(e, table, i) for i, e in enumerate(_items(spec["edges"], "edges"))]
    if len({edge["id"] for edge in edges}) != len(edges):
        raise ValueError("duplicate route IDs")
    distances = [_distance(d, table) for d in _items(spec.get("distances", []), "distances")]
    # Every connected component must have an absolute origin or a finite domain.
    reachable = set(placed) | set(domains)
    while True:
        new = {
            v for e in edges if e["u"] in reachable or e["v"] in reachable for v in (e["u"], e["v"])
        } - reachable
        if not new:
            break
        reachable.update(new)
    if len(reachable) != len(table):
        raise Underdetermined("each component needs an anchor or a finite position domain")

    tried, sampled, issues = 0, False, []

    def visit():
        nonlocal tried, sampled
        if tried >= budget:
            raise _Limit
        tried += 1
        try:
            binding = check(placed) if check else None
            error, parts, routes = _audit(
                board,
                gap,
                margin,
                table,
                placed,
                edges,
                distances,
                binding["stations"] if binding else {},
            )
            if not error and len(placed) == len(table):
                result = _result(board, "pass", [], tried, parts, routes)
                if check:
                    report = check(placed, routes)
                    result.update(state=report["state"], placement=report, scope=report["scope"])
                    if report["missing"]:
                        result["issues"] = ["Unverified stations: " + ", ".join(report["missing"])]
                return result
        except ValueError as exc:
            error = str(exc)
        if error:
            if len(issues) < 8 and error not in issues:
                issues.append(error)
            return None

        finite = [k for k in domains if k not in placed]
        if finite:
            key = min(finite, key=lambda k: len(domains[k]))
            points = domains[key]
        else:
            links = (e for e in edges if (e["u"] in placed) != (e["v"] in placed))
            edge = max(links, key=lambda e: int(bool(e["lengths"])) + int(bool(e["angles"])))
            key, points, approximate = _positions(edge, placed, board, step, budget, grids)
            sampled |= approximate
        for point in points:
            placed[key] = point
            found = visit()
            del placed[key]
            if found:
                return found
        return None

    try:
        found = visit()
    except (_Limit, RecursionError):
        return _result(board, "unknown", ["search budget or depth exceeded"] + issues, tried)
    if found:
        return found
    reason = "sampled positions exhausted" if sampled else "finite placement domain exhausted"
    return _result(board, "unknown" if sampled else "fail", [reason] + issues, tried)


# Nominal compact modules. A caller may supply measured envelopes by kind or ID.
_DEFAULT = {
    "source": (24, 24),
    "hwp": (20, 18),
    "pbs": (30, 30),
    "mirror": (22, 22),
    "coupler": (28, 22),
    "gate": (52, 26),
    "dump": (16, 16),
}
_DIR = {"+x": [1, 0], "-x": [-1, 0], "+y": [0, 1], "-y": [0, -1]}


@dataclass(frozen=True)
class _Frame:
    """Build the trunk along local y, with every output pointing along local +x."""

    width: float
    height: float
    swap: bool
    invert: bool

    def board(self, x, y):
        if self.invert:
            x = self.width - x
        return [y, x] if self.swap else [x, y]

    def local(self, xy):
        x, y = xy[::-1] if self.swap else xy
        return [self.width - x if self.invert else x, y]

    def dimensions(self, size):
        return size[::-1] if self.swap else size


def _fanout_inputs(n, board_mm, spacing_mm, direction, sizes, output_positions_mm):
    """Validate the complete geometry before making any feasibility claims."""
    if type(n) is not int or n < 1:
        raise ValueError("n must be a positive integer")
    board = _pair(board_mm, True)
    spacing = _num(spacing_mm, EPS)
    if not isfinite(dist((0, 0), board)):
        raise ValueError("board diagonal exceeds numeric range")
    if isinstance(direction, (list, tuple)):
        unit = _pair(direction)
        direction = next((k for k, d in _DIR.items() if d == unit), None)
    if not isinstance(direction, str) or direction not in _DIR:
        raise ValueError("direction must be a cardinal board axis")
    swap = direction[1] == "y"
    frame = _Frame(*(board[::-1] if swap else board), swap, direction[0] == "-")
    positions = None
    if output_positions_mm is not None:
        if len(_items(output_positions_mm, "output_positions_mm")) != n:
            raise ValueError("provide one center per output")
        positions = [frame.local(_pair(p)) for p in output_positions_mm]

    sizes = {} if sizes is None else sizes
    if not isinstance(sizes, dict):
        raise ValueError("sizes must map layout IDs or kinds to dimensions")
    overrides = {}
    for key, value in sizes.items():
        if key not in _DEFAULT and key not in ("IN", "TURN"):
            match = re.fullmatch(r"([FGDHP])([1-9][0-9]*)|M([1-9][0-9]*)[ab]", _name(key))
            if not match or int(match[2] or match[3]) > n - int(match[1] in ("H", "P")):
                raise ValueError("unknown size override: " + key)
        overrides[key] = _pair(value, True)
    return board, spacing, direction, frame, positions, overrides


def fanout_layout(
    n,
    board_mm=(450, 350),
    spacing_mm=100,
    *,
    steering=False,
    independent=False,
    budget=4096,
    direction="+x",
    sizes=None,
    output_positions_mm=None,
    gap_mm=3,
    margin_mm=5,
    radius_mm=1,
    planning_pitch=None,
):
    """Search serial taps with optional local power gates and steering pairs.

    spacing_mm constrains the distance between the final two coupler centers.
    Input dimensions refer to a +x output before rotation into the board frame.
    """
    board, spacing, direction, frame, requested, sizes = _fanout_inputs(
        n, board_mm, spacing_mm, direction, sizes, output_positions_mm
    )
    if type(independent) is not bool or (steering is not None and type(steering) is not bool):
        raise ValueError("expected boolean independent and boolean or null steering")
    budget = _budget(budget)
    gap, margin, radius = _num(gap_mm, 0), _num(margin_mm, 0), _num(radius_mm, 0)
    width, height = frame.width, frame.height

    # This rounds proposed separations up, never a requested port or measured datum.
    # Only a separate kit binding can establish hole alignment.
    def up(value):
        if planning_pitch is None or requested:
            return value
        return ceil(value / planning_pitch) * planning_pitch

    def size(key, kind):
        return sizes.get(key, sizes.get(kind, _DEFAULT[kind]))

    def half_width(key, kind):
        return size(key, kind)[0] / 2

    def half_height(key, kind):
        return size(key, kind)[1] / 2

    def emitter(i):
        return (f"P{i}", "pbs") if i < n else ("TURN", "mirror")

    if n * (4 if independent else 2) > 10000:
        return _result(board, "unknown", ["fan-out exceeds planar search capacity"])
    if n > 1:
        if requested and abs(dist(*requested[-2:]) - spacing) > EPS:
            return _result(board, "fail", ["requested final pair violates spacing_mm"])
        minimum = sum(min(size(f"F{i}", "coupler")) / 2 for i in (n - 1, n)) + gap
        if spacing < minimum - EPS:
            return _result(board, "fail", ["final pair violates coupler clearance"])
        if spacing > dist(board, [0, 0]) + EPS:
            return _result(board, "fail", ["final spacing exceeds board diagonal"])
        if requested is None and (n - 2) * gap + spacing > height + EPS:
            return _result(board, "fail", ["insufficient transverse span for collinear ports"])

    # Use individual pitch minima. Multiplying the largest by n could falsely
    # reject a trunk with a single oversize plate.
    first = margin + size("IN", "source")[1] + gap + half_height(*emitter(1))
    if n > 1:
        first += size("H1", "hwp")[1] + gap
    pitches = [
        half_height(*emitter(i - 1)) + size(f"H{i}", "hwp")[1] + half_height(*emitter(i)) + 2 * gap
        for i in range(2, n)
    ]
    x0 = margin + max(
        half_width("IN", "source"),
        half_width("TURN", "mirror"),
        max(
            (max(half_width(f"H{i}", "hwp"), half_width(f"P{i}", "pbs")) for i in range(1, n)),
            default=0,
        ),
    )
    x0 = up(x0)
    outx = -up(-width + margin + max(half_width(f"F{i}", "coupler") for i in range(1, n + 1)))
    required = (
        first + sum(pitches) + (spacing if n > 1 else 0) + margin + half_height("TURN", "mirror")
    )
    if requested is None and required > height + EPS:
        return _result(board, "fail", ["trunk and final spacing exceed transverse span"])

    def trial(rows, ports, offset, sign, stagger):
        nodes, edges = [], []

        def add(key, kind, x, y):
            nodes.append(
                dict(
                    id=key,
                    kind=kind,
                    center_mm=frame.board(x, y),
                    size_mm=frame.dimensions(size(key, kind)),
                )
            )

        def link(u, v):
            edges.append({"from": u, "to": v, "radius_mm": radius})

        add("IN", "source", x0, up(margin + half_height("IN", "source")))
        last = "IN"
        for i, (y, (fx, fy)) in enumerate(zip(rows, ports, strict=True), 1):
            src, kind = emitter(i)
            if i < n:
                plate = f"H{i}"
                add(
                    plate,
                    "hwp",
                    x0,
                    y - up(half_height(src, kind) + gap + half_height(plate, "hwp")),
                )
                link(last, plate)
                last = plate
            add(src, kind, x0, y)
            link(last, src)
            last = branch = src
            x = x0 + max(half_width(src, kind), half_width("IN", "source"))
            if independent:
                gate, dump = f"G{i}", f"D{i}"
                gx = up(x + gap + half_width(gate, "gate"))
                add(gate, "gate", gx, y)
                add(
                    dump,
                    "dump",
                    gx,
                    y + sign * up(half_height(gate, "gate") + gap + half_height(dump, "dump")),
                )
                link(branch, gate)
                link(gate, dump)
                branch, x = gate, gx + half_width(gate, "gate")
            if offset:
                a, b = f"M{i}a", f"M{i}b"
                span = max(half_width(a, "mirror"), half_width(b, "mirror"))
                mx = up(x + gap + span)
                if stagger and i % 2 == 0:
                    mx += up(gap + 2 * span)
                if fx <= mx:
                    return _result(board, "fail", [f"no forward run for {a} / {b}"])
                add(a, "mirror", mx, y)
                add(b, "mirror", mx, fy)
                link(branch, a)
                link(a, b)
                branch = b
            elif fx <= x:
                return _result(board, "fail", [f"no forward run for F{i}"])
            add(f"F{i}", "coupler", fx, fy)
            link(branch, f"F{i}")
        rules = [{"from": f"F{n - 1}", "to": f"F{n}", "distance_mm": spacing}] if n > 1 else []
        return layout(
            dict(
                board_mm=board,
                nodes=nodes,
                edges=edges,
                gap_mm=gap,
                margin_mm=margin,
                distances=rules,
                budget=1,
            )
        )

    offsets = [0] if steering is not True else []
    if steering is not False:
        dy = gap + max(
            half_height(f"M{i}a", "mirror") + half_height(f"M{i}b", "mirror")
            for i in range(1, n + 1)
        )
        offsets.extend([-up(dy), up(dy), -up(dy + 10), up(dy + 10)])
    steps = [pitches]
    if not requested and pitches:
        uniform = max(pitches)
        for pitch in sorted({uniform, max(uniform, spacing), uniform + 10}):
            candidate = [pitch] * len(pitches)
            if candidate not in steps:
                steps.insert(0, candidate)

    tries, problems = 0, []
    signs = (-1, 1) if independent else (-1,)
    for delta, sequence, sign, stagger in product(offsets, steps, signs, (False, True)):
        if stagger and (not delta or n == 1):
            continue
        if tries >= budget:
            return _result(board, "unknown", ["fan-out search budget exceeded"] + problems, tries)
        tries += 1
        if requested:
            ports = requested
            rows = [y - delta for x, y in ports]
        else:
            rows = [up(max(first, margin + half_height("F1", "coupler") - delta))]
            for step in sequence:
                rows.append(rows[-1] + up(step))
            if n > 1:
                rows.append(rows[-1] + spacing)
            ports = [[outx, y + delta] for y in rows]
        if rows[0] < first - EPS or any(b <= a for a, b in zip(rows, rows[1:])):
            reason = "outputs require different trunk origin, ordering or routing"
        else:
            result = trial(rows, ports, delta, sign, stagger)
            if result["state"] == "pass":
                checks = ["Verify mounted dimensions and clear apertures."]
                if independent:
                    checks.append(
                        "Each gate contains a HWP and PBS. Internal clearance needs review."
                    )
                outputs = [
                    dict(id=f"F{i}", center_mm=frame.board(*p), direction=_DIR[direction][:])
                    for i, p in enumerate(ports, 1)
                ]
                result.update(
                    evaluated=tries,
                    steering=bool(delta),
                    independent=independent,
                    staggered_steering=stagger,
                    outputs=outputs,
                    spacing_mm=dist(*ports[-2:]) if n > 1 else None,
                    review=checks,
                )
                return result
            reason = result["issues"][-1]
        if reason not in problems and len(problems) < 8:
            problems.append(reason)
    return _result(board, "unknown", ["no fit in tested trunk patterns"] + problems, tries)


def svg(result):
    """Render a self-contained board drawing, including JSON-round-tripped views."""
    if not isinstance(result, dict) or not {"dimensions", "state", "scope"} <= result.keys():
        raise ValueError("expected a layout result")
    # Design.view returns JSON-safe rational literals. Normalize them before formatting.
    drawing = core.loads(core.dumps(result))
    width, height = _pair(drawing["dimensions"], True)
    if drawing["state"] not in ("pass", "fail", "unknown"):
        raise ValueError("unexpected layout state")
    state = drawing["state"]
    detail = escape(_name(drawing["scope"]))
    font = min(width / 60, max(width, height) / 72)
    pad = 5 * font
    coupling = drawing.get("coupling")
    extra = 0 if not coupling else font * (3 + 1.7 * ((len(coupling["assignments"]) + 2) // 3))
    span, total = width + 2 * pad, height + 2 * pad + extra
    colors = {
        "hwp": "#fce3a5",
        "pbs": "#b8dff3",
        "mirror": "#bde8dd",
        "coupler": "#b6ddfa",
        "source": "#ffd5bc",
        "gate": "#e2d8ff",
        "dump": "#f9c5d2",
    }
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1120" height="{total / span * 1120:.2f}" '
        f'viewBox="{-pad:g} {-pad:g} {span:g} {total:g}" role="img">',
        f"<title>HKSOP · {width:g} × {height:g} mm · {state}</title><desc>{detail}</desc>",
        '<rect x="-50%" y="-50%" width="200%" height="200%" fill="#f7fafc"/>',
        f'<g font-family="system-ui,sans-serif" fill="#16344a" font-size="{font:g}">',
        f'<text y="{-2 * font:g}" font-size="{1.35 * font:g}" font-weight="700">'
        f"HKSOP  /  {width:g} × {height:g} mm  ·  layout {state}</text>",
        f'<rect width="{width:g}" height="{height:g}" fill="white" stroke="#32566b" '
        f'stroke-width="{font / 7:g}"/>',
    ]
    if drawing.get("spacing_mm") is not None:
        spacing = _num(drawing["spacing_mm"], 0)
        out.append(
            f'<text x="{width:g}" y="{-2 * font:g}" text-anchor="end">'
            f"Final pair  {spacing:g} mm</text>"
        )

    # Display a measurement scale without suggesting a manufactured hole grid.
    rough = max(width, height) / 8
    decade = 10 ** floor(log10(rough))
    tick = next(m * decade for m in (1, 2, 5, 10) if m * decade >= rough)
    out.append(f'<g font-size="{font * 0.8:g}" fill="#466579">')
    for i in range(1, int(width / tick)):
        x = i * tick
        out.append(
            f'<path d="M{x:g} 0 V{height:g}" stroke="#e1ebef" stroke-width="{font / 12:g}"/>'
            f'<text x="{x:g}" y="{height + 1.3 * font:g}" text-anchor="middle">{x:g}</text>'
        )
    for i in range(1, int(height / tick)):
        y = height - i * tick
        out.append(
            f'<path d="M0 {y:g} H{width:g}" stroke="#e1ebef" stroke-width="{font / 12:g}"/>'
            f'<text x="{-font * 0.6:g}" y="{y + font * 0.3:g}" text-anchor="end">{i * tick:g}</text>'
        )
    out.append("</g>")

    parts = _items(drawing.get("parts", []), "parts")
    dumps = {p["id"] for p in parts if p["kind"] == "dump"}
    placement = drawing.get("placement", {})
    installed = placement.get("stations", {})
    if installed:
        grid = placement["board"]
        pitch = _num(grid["pitch_mm"], EPS)
        ox, oy = _pair(grid["origin_mm"])
        out.append(
            f'<defs><pattern id="grid" patternUnits="userSpaceOnUse" x="{ox - pitch / 2:g}" y="{height - oy - pitch / 2:g}" width="{pitch:g}" height="{pitch:g}"><circle cx="{pitch / 2:g}" cy="{pitch / 2:g}" r="{min(1, pitch / 8):g}" fill="#cad6df"/></pattern></defs>'
        )
        r = min(1, pitch / 8, ox / 2, oy / 2)
        xmax = ox + floor((width - 2 * ox + EPS) / pitch) * pitch
        ymax = oy + floor((height - 2 * oy + EPS) / pitch) * pitch
        out.append(
            f'<rect x="{ox - r:g}" y="{height - ymax - r:g}" width="{xmax - ox + 2 * r:g}" height="{ymax - oy + 2 * r:g}" fill="url(#grid)"/>'
        )
        for point in placement.get("occupied_holes_mm", []):
            x, y = _pair(point)
            out.append(
                f'<path d="M{x - 2:g} {height - y - 2:g} l4 4 m-4 0 l4 -4" stroke="#ae4224" stroke-width="1"/>'
            )
    for route in _items(drawing.get("routes", []), "routes"):
        (x0, y0), (x1, y1) = map(_pair, route["points_mm"])
        x, y = x0 / 2 + x1 / 2, height - y0 / 2 - y1 / 2
        angle = _num(route["angle_deg"])
        length = _num(route["length_mm"], 0)
        source, target = _name(route["from"]), _name(route["to"])
        color = "#b84629" if target.partition(".")[0] in dumps else "#007776"
        out.extend(
            [
                f'<g stroke="{color}" fill="{color}" stroke-width="{font / 5:g}">',
                f"<title>{escape(source)} → {escape(target)} · {length:.4g} mm / {angle:.3f}°</title>",
                f'<path d="M{x0:g} {height - y0:g} L{x1:g} {height - y1:g}"/>',
                f'<path transform="translate({x:g} {y:g}) rotate({-angle:g}) scale({font / 7:g})" '
                'stroke="none" d="M3 0 L-2 -2 L-2 2 Z"/></g>',
            ]
        )
    for part in parts:
        x, y = _pair(part.get("envelope_center_mm", part["center_mm"]))
        name, kind = escape(_name(part["id"])), _name(part["kind"])
        if kind == "port":
            out.append(
                f'<circle cx="{x:g}" cy="{height - y:g}" r="{font / 3:g}" fill="#ae5a22"/><text x="{x:g}" y="{height - y - font * 0.7:g}" text-anchor="middle">{name}</text>'
            )
            continue
        w, h = _pair(part["size_mm"], True)
        fill = (
            "#ffded4" if part["id"] in placement.get("missing", {}) else colors.get(kind, "#e5edf4")
        )
        label = min(font, h * 0.55, w / (0.8 * len(part["id"])))
        label_y = height - y + 0.34 * label
        if part["id"] in installed:
            label = min(label, h / 3)
            label_y = (
                height - y - h / 2 - 0.2 * label
                if y + h / 2 + label * 1.5 < height
                else height - y + 0.32 * label
            )
        out.extend(
            [
                f"<g><title>{name} · {escape(kind)} · ({x:g}, {y:g}) mm · {w:g} × {h:g} mm</title>",
                f'<rect x="{x - w / 2:g}" y="{height - y - h / 2:g}" width="{w:g}" height="{h:g}" '
                f'rx="{label / 3:g}" fill="{fill}" stroke="#244764" stroke-width="{font / 10:g}"/>',
                f'<text x="{x:g}" y="{label_y:g}" font-size="{label:g}" '
                f'text-anchor="middle" font-weight="650">{name}</text></g>',
            ]
        )
        if station := installed.get(part["id"]):
            title = escape(_name(station["record"]))
            if mount := station.get("mount"):
                status = {
                    "pending": "PENDING",
                    "review_blocked": "BLOCKED",
                    "installed_nominal": "NOMINAL",
                }[mount["state"]]
                label_size = min(font, w / 6.5, h / 12)
                color = {"PENDING": "#944017", "BLOCKED": "#a11d2b", "NOMINAL": "#115549"}[status]
                out.append(
                    f'<text x="{x:g}" y="{height - y - h * 0.15:g}" text-anchor="middle" font-size="{label_size:g}" fill="{color}">{status}</text>'
                )
                title += " · " + status
                if settings := mount.get("controls"):
                    for axis, unit in (("x", "mm"), ("y", "mm"), ("yaw", "°"), ("pitch", "°")):
                        title += f" · {axis} {_num(settings[axis]):+g}{unit}"
            out.append(f"<g><title>{title}</title>")
            for hole in station["holes_mm"]:
                u, v = _pair(hole)
                out.append(
                    f'<circle cx="{u:g}" cy="{height - v:g}" r="2" fill="white" stroke="#447187" stroke-width=".6"/>'
                )
            u, v = _pair(station["anchor_mm"])
            a, b = _pair(station["center_mm"])
            out.append(
                f'<path d="M{u:g} {height - v:g} L{a:g} {height - b:g}" stroke="#964927" stroke-width=".8"/><circle cx="{a:g}" cy="{height - b:g}" r="1.1" fill="#964927"/></g>'
            )
    if "module" in drawing:
        package = drawing["module"]
        out.append(
            f'<text text-anchor="end" x="{width:g}" y="{-2 * font:g}">Z {_num(package["height_mm"], 0):g} mm · grid {_num(package["grid_mm"], 0):g} mm</text>'
        )
        for xy in package["holes_mm"]:
            x, y = _pair(xy)
            out.append(
                f'<circle cx="{x:g}" cy="{height - y:g}" r="{0.53 * font:g}" fill="white" stroke="#557083" stroke-width="0.7"/>'
            )
        for pin, datum in package["ports"].items():
            x, y = _pair(datum["point_mm"])
            dx, dy = _pair(datum["direction"])
            start = -3.5 * font if datum["side"] == "in" else 0
            x0, y0 = x + start * dx, height - y - start * dy
            x1, y1 = x0 + 3.5 * font * dx, y0 - 3.5 * font * dy
            angle = degrees(atan2(-dy, dx))
            out.append(
                f'<g fill="#c5521b"><path d="M{x0:g} {y0:g} L{x1:g} {y1:g}" stroke="#c5521b" stroke-width="1"/>'
                f'<path transform="translate({x1:g} {y1:g}) rotate({angle:g})" d="M1 0 L-3 -1.8 L-3 1.8 Z"/>'
                f'<circle cx="{x:g}" cy="{height - y:g}" r="1.7"/>'
                f'<text x="{x + 1.35 * font:g}" y="{height - y + 0.4 * font:g}">{escape(_name(pin))}</text></g>'
            )
    if drawing.get("issues"):
        note = escape(_name(drawing["issues"][0]))
        out.append(
            f'<text x="{width / 2:g}" y="{-0.55 * font:g}" fill="#9a3215" text-anchor="middle">{note}</text>'
        )
    message = "Envelope study only · mounting unverified"
    if installed:
        message = f"2D mounting {escape(_name(placement['state']))} · pitch {pitch:g} mm · {placement['holes']} assigned holes"
    if "module" in drawing:
        message = "Module datums · nominal envelopes"
    out.append(
        f'<text y="{height + 3.4 * font:g}">XY · lower left origin · {message} · review only</text>'
    )
    if coupling:
        status = escape(_name(coupling["state"]))
        structure = escape(_name(coupling["structure"]))
        out.append(
            f'<text y="{height + 5.4 * font:g}" font-weight="700">Steering pairs · {structure}    /    Joint alignment · {status}</text>'
        )
        for i, (head, mirrors) in enumerate(coupling["assignments"].items()):
            path = " → ".join([*mirrors, head]) if len(mirrors) == 2 else head + " · unassigned"
            out.append(
                f'<text x="{i % 3 * width / 3:g}" y="{height + (7.2 + 1.7 * (i // 3)) * font:g}">{escape(path)}</text>'
            )
    out.append("</g></svg>")
    return "\n".join(out)
