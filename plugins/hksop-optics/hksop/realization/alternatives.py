"""Finite, replayable layout alternatives. Only nominated distances may be changed."""

from copy import deepcopy
from itertools import product
from math import ceil

from hksop.engine import sizing
from hksop.language import core
from hksop.library import catalog
from hksop.realization import matching


def _stations(placement):
    stations = placement.get("stations", {})
    core.check(isinstance(stations, dict) and len(stations) <= 96, "Invalid station list")
    for name, spec in stations.items():
        core.ident(name)
        core.check(isinstance(spec, dict), "Invalid station: " + name)
        core.check(
            "auto" not in spec or spec["auto"] is True, "Expected auto=true or an explicit kit"
        )
    return stations


def enabled(placement):
    if not isinstance(placement, dict):
        return False
    stations = _stations(placement)
    return "search" in placement or any("auto" in spec for spec in stations.values())


def budget(placement):
    core.check(isinstance(placement, dict), "Expected placement")
    config = placement.get("search", {})
    core.keys(config, "", "budget movable lengths_mm")
    n = config.get("budget", 32)
    core.check(type(n) is int and 1 <= n <= 256, "Search budget must be 1 to 256")
    return n


def _shifts(slides, moves, gaps, pitch):
    """Enumerate feasible integer moves in request order, pruning whole subtrees."""
    names = list(slides)
    upstream = {after: name for name, (_, after) in slides.items()}
    downstream = {before: name for name, (before, _) in slides.items()}
    core.check(len(upstream) == len(downstream) == len(slides), "Ambiguous shared air gap")
    # Strictly positive residual length: an exact N-pitch gap may shrink by N-1.
    slack = {leg: ceil(value / pitch) - 1 for leg, value in gaps.items()}
    fixed = {}

    def limit(name, sign):
        # An unassigned neighbour can move away, subject to its own next gap.
        if name is None:
            return 0
        if name in fixed:
            return sign * fixed[name]
        before, after = slides[name]
        leg, adjacent = (after, downstream) if sign > 0 else (before, upstream)
        return min(moves[name], slack[leg] + limit(adjacent.get(leg), sign))

    def visit(i):
        if i == len(names):
            yield {
                leg: length
                + pitch * (fixed.get(downstream.get(leg), 0) - fixed.get(upstream.get(leg), 0))
                for leg, length in gaps.items()
            }
            return
        name = names[i]
        lo, hi = -limit(name, -1), limit(name, 1)
        for distance in range(max(-lo, hi) + 1):
            for step in (distance, -distance) if distance else (0,):
                if lo <= step <= hi:
                    fixed[name] = step
                    yield from visit(i + 1)
                    del fixed[name]

    yield from visit(0)


def layouts(request):
    """Only materialize positive-gap geometries. The pipeline budgets actual trials."""
    setup = request.get("placement")
    budget(setup)
    _stations(setup)
    config = setup.get("search", {})
    document = request.get("document")
    core.check(
        isinstance(document, dict) and isinstance(document.get("maps"), dict), "Expected maps"
    )
    maps = document["maps"]
    board = setup.get("board")
    core.check(isinstance(board, dict), "Expected board")
    pitch = core.number(board.get("pitch_mm"))
    core.check(pitch > 0, "Board pitch must be positive")
    lengths = config.get("lengths_mm", {})
    moves = config.get("movable", {})
    core.check(isinstance(lengths, dict) and isinstance(moves, dict), "Expected layout variables")
    core.check(len(moves) <= 96, "Too many movable stations")
    if moves:
        core.topology(document)  # Validate acyclic chains before following neighbours.
    legs = {k: m for k, m in maps.items() if isinstance(m, dict) and m.get("op") == "bench_space"}

    def initial(name):
        core.check(name in legs, f"Not a free-space leg: {name}")
        params = legs[name].get("params")
        core.check(isinstance(params, dict), "Missing air gap parameters")
        value = core.number(params.get("length"))
        core.check(value > 0, f"Expected positive initial length at {name}")
        return value

    for name, values in lengths.items():
        initial(name)
        core.check(
            isinstance(values, list)
            and 0 < len(values) <= 256
            and all(core.number(v) > 0 for v in values),
            "Supply positive leg lengths",
        )
    slides, gaps = {}, {}
    for name, n in moves.items():
        core.check(type(n) is int and 1 <= n <= 128, "Expected integer travel in pitches")
        core.check(name in maps, f"Unknown movable map: {name}")
        m = maps[name]
        core.check(
            len(m["in"]) == len(m["out"]) == 1 and m["op"] not in ("bench_space", "group"),
            "Movable map needs one input and one output",
        )
        before = [k for k, leg in legs.items() if leg["out"] == m["in"]]
        after = [k for k, leg in legs.items() if leg["in"] == m["out"]]
        core.check(len(before) == len(after) == 1, "Movable map must be between two air gaps")
        for key in before + after:
            gaps[key] = initial(key)
            core.check(key not in lengths, "Cannot both set and slide an air gap")
        slides[name] = before[0], after[0]
    for point in product(*lengths.values()):
        for shifted in _shifts(slides, moves, gaps, pitch):
            changed = dict(zip(lengths, point, strict=True)) | shifted
            trial = deepcopy(request)
            trial["placement"].pop("search", None)
            for leg, value in changed.items():
                trial["document"]["maps"][leg]["params"]["length"] = value
            yield trial, changed


def _choices(index, table, station, spec, doc, trace, summary):
    core.keys(spec, "auto", "candidates requirements filters sku_order")
    core.check(spec["auto"] is True, "Expected auto=true or an explicit kit")
    pref = spec.get("sku_order", [])
    core.check(
        isinstance(pref, list) and all(isinstance(k, str) for k in pref), "Invalid SKU preference"
    )
    variants = spec.get("candidates", [{}])
    core.check(
        isinstance(variants, list) and 0 < len(variants) <= 64, "Expected 1 to 64 candidate poses"
    )
    req = spec.get("requirements", {})
    core.keys(req, "", "mount base adjustment motion height_mm")
    filters = spec.get("filters", {})
    core.check(isinstance(filters, dict), "Expected catalog filters")
    shared = None
    kinds = set()
    for key in core.validate(doc):
        node = doc["maps"][key]
        if (node.get("hardware") or key) != station:
            continue
        vector = trace["vectors"][node["in"][0]]
        kind, keys = sizing.options(node, vector, doc.get("factors", {}), filters)
        kinds.add(kind)
        shared = set(keys) if shared is None else shared.intersection(keys)
        wave = vector["lambda"]
    core.check(len(kinds) == 1, "Auto station must identify visits to one operation")
    if not shared:
        raise core.Unknown("No shared catalog SKU at " + station)
    ordered = sizing.rank([table[k] for k in shared])
    ordered.sort(key=lambda r: pref.index(r["sku"]) if r["sku"] in pref else len(pref))
    choices = []
    for variant in variants:
        core.keys(variant, "", "record yaw_deg anchor_mm optical")
    for part in ordered:
        sku = part["sku"]
        for variant in variants:
            requirements = dict(req, wavelength_nm=wave)
            requirements.update({k: v for k, v in variant.items() if k in ("optical", "record")})
            audit = matching.candidates(index, kind, sku, requirements=requirements)
            for status in ("rejected", "pending"):
                for row in audit[status]:
                    if len(summary) < 128:
                        summary.append(
                            dict(
                                station=station,
                                sku=sku,
                                record=row["record"],
                                state=status,
                                reasons=row["reasons"],
                            )
                        )
            for row in audit["options"]:
                candidate = dict(variant, record=row["record"], optical=row["optical"])
                choices.append((candidate, dict(row, sku=sku)))
    if not choices:
        raise core.Unknown("No verified complete optical and mechanical assembly at " + station)
    return choices


def combinations(index, doc, setup, trace, summary):
    """A shared physical station receives exactly one installation across all visits."""
    stations = _stations(setup)
    core.check(stations, "Missing physical stations")
    table = catalog.catalog()
    choices = {
        k: _choices(index, table, k, v, doc, trace, summary)
        for k, v in stations.items()
        if "auto" in v
    }
    for group in product(*choices.values()):
        actual = deepcopy(setup)
        selected = {}
        for name, (candidate, binding) in zip(choices, group, strict=True):
            actual["stations"][name] = candidate
            selected[name] = binding
        yield actual, selected
