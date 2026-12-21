"""Clear-aperture screening on the actual legs of a passive fibre fan-out."""

from dataclasses import dataclass
from fractions import Fraction as Q
from math import acos, degrees, dist

from hksop.design.layout import _num, fanout_layout, layout
from hksop.language import core
from hksop.library import aperture
from hksop.library.catalog import catalog, select


@dataclass(frozen=True)
class Beam:
    wave: Q
    q: tuple | None
    bound: Q | None
    loss: Q | None

    def radius(self, distance):
        if self.q is None:
            return float(self.bound)
        x, y = self.q
        w = aperture.radius_mm({"lambda": self.wave, "qRe": x + distance, "qIm": y})
        return max(w, float(self.bound or 0))

    def rule(self, incidence):
        """Keep exact inputs in the graph. The local q and catalog stop are resolved on replay."""
        rule = {"incidence_deg": Q(str(incidence))}
        if self.bound is not None:
            rule["radius_mm"] = self.bound
        if self.loss is not None:
            rule["max_loss"] = self.loss
        return rule

    @property
    def model(self):
        if self.q is None:
            return "conservative_radius"
        return "gaussian_with_radius_floor" if self.bound is not None else "gaussian"


def launch(req, source, wave):
    """The IN station is the collimated launch plane. All later legs are free space."""
    spec = req.get("aperture", {})
    core.keys(spec, "", "qRe qIm radius_mm max_loss")
    q = None
    for data in (source, spec):
        if "qRe" in data or "qIm" in data:
            core.check({"qRe", "qIm"} <= data.keys(), "provide both qRe and qIm in mm")
            pair = core.number(data["qRe"]), core.number(data["qIm"])
            core.check(q is None or q == pair, "conflicting launch q parameters")
            q = pair
    bound = None
    if "radius_mm" in spec:
        core.check("qRe" not in spec, "provide either aperture.radius_mm or aperture q")
        bound = core.number(spec["radius_mm"])
        core.check(_num(bound) > 0, "aperture.radius_mm must be positive")
    if q is None and bound is None:
        core.check("aperture" not in req, "aperture requires a radius or a launch q")
        return None
    loss = core.number(spec["max_loss"]) if "max_loss" in spec else None
    if loss is not None:
        core.check(0 < loss <= 1, "max_loss must be a fraction in (0, 1]")
    aperture.factor(loss)
    beam = Beam(wave, q, bound, loss)
    beam.radius(0)
    return beam


def _maximum(a, b):
    return [max(float(x), float(y)) for x, y in zip(a, b, strict=True)]


def _span(part):
    # Nominal optical format only. A sleeve class is not a clear aperture.
    if part["kind"] == "hwp":
        return {"SM05": 12.7, "SM1": 25.4}.get(part.get("sleeve"), 0)
    return float(part.get("edge_mm", part.get("diameter_mm", 0)))


def _envelope(part, defaults):
    """Scale one-inch planning allowances. A mounted drawing is still needed."""
    kind = part["kind"]
    size = _span(part)
    baseline = defaults[kind]
    if kind in ("mirror", "hwp", "pbs") and size:
        return [max(size, dim * size / 25.4) for dim in baseline]
    return _maximum(baseline, (size, size))


def provisional_sizes(defaults, overrides):
    """An unverified legacy proposal still needs its full planning allowance."""
    sizes = dict(defaults)
    kinds = dict(
        IN="source", TURN="mirror", H="hwp", P="pbs", F="coupler", G="gate", D="dump", M="mirror"
    )
    for name, size in overrides.items():
        kind = name if name in defaults else kinds.get(name, kinds.get(name[0]))
        sizes[name] = _maximum(size, defaults[kind])
    return sizes


def provisional_options(kind, wave, table, defaults):
    """Use the largest familiar format that fits the existing nominal plan."""
    options = select(kind, wave)
    fitting = [
        k
        for k in options
        if all(a <= b for a, b in zip(_envelope(table[k], defaults), defaults[kind], strict=True))
    ]
    size = max((_span(table[k]) for k in fitting), default=0)
    return [k for k in fitting if _span(table[k]) == size]


def _incidence(name, incoming, outgoing):
    # At a reflecting surface the normal bisects the reversed incident ray
    # and the outgoing ray. PBS clear apertures refer to the external faces.
    a, b = incoming[name], outgoing[name]
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return 0.5 * degrees(acos(max(-1, min(1, -dot))))


def _details(coarse, sizes, gap, beam):
    """Resolve each gate into separate HWP and PBS centres with an air gap.

    The PBS stays at the branch and dump intersection. The compound gate
    reserves enough width on both sides for the upstream plate.
    """
    dx, dy = coarse["outputs"][0]["direction"]
    nodes, gates = {}, set()
    for row in coarse["parts"]:
        name = row["id"]
        if row["kind"] != "gate":
            nodes[name] = row
            continue
        gates.add(name)
        x, y = row["center_mm"]
        plate, cube = sizes[name + "H"], sizes[name + "P"]
        separation = (plate[0] + cube[0]) / 2 + gap
        for suffix, kind, size, offset in (("H", "hwp", plate, separation), ("P", "pbs", cube, 0)):
            nodes[name + suffix] = dict(
                id=name + suffix,
                kind=kind,
                center_mm=[x - dx * offset, y - dy * offset],
                size_mm=size if dx else size[::-1],
            )

    distance = {"IN": Q(0)}
    incoming, outgoing = {}, {}
    edges = []

    def link(u, v, minimum):
        a, b = nodes[u]["center_mm"], nodes[v]["center_mm"]
        length = dist(a, b)
        distance[v] = distance[u] + Q(str(length))
        incoming[v] = outgoing[u] = [(y - x) / length for x, y in zip(a, b, strict=True)]
        # In a drift w(z) is convex, so the larger endpoint bounds the whole leg.
        radius = max(beam.radius(distance[u]), beam.radius(distance[v]))
        edges.append({"from": u, "to": v, "radius_mm": max(minimum, radius * multiple)})

    multiple = aperture.factor(beam.loss)
    for route in coarse["routes"]:
        u, v = route["from"], route["to"]
        if u in gates:
            u += "P"
        if v in gates:
            link(u, v + "H", route["radius_mm"])
            link(v + "H", v + "P", route["radius_mm"])
        else:
            link(u, v, route["radius_mm"])
    return nodes, edges, distance, incoming, outgoing


def _mounts(row, table, rank):
    """Only an explicit SKU request can admit a legacy proxy to the shortlist."""
    choices = select("mount", None, diameter_mm=row["diameter_mm"], axes=2)
    return sorted(
        (k for k in choices if table[k]["brand"] == "LBTEK" or k in rank),
        key=lambda k: (rank.get(k, len(rank)), k),
    )


def _choose(kind, distance, incidence, beam, table, rank, filters, compact):
    radius = beam.radius(distance)
    checks, mounts = {}, {}
    body_excluded = False
    for sku in select(kind, beam.wave, **filters):
        part = table[sku]
        limits = part.get("aoi_deg")
        if limits and not limits[0] <= incidence <= limits[1]:
            checks[sku] = dict(state="fail", reason="outside incidence range")
            continue
        test = aperture.check(radius, part.get("clear_mm"), incidence, max_loss=beam.loss)
        # Outside dimensions are an upper bound only. They can rule out a
        # body, but never validate an undocumented opening.
        outside = part.get("diameter_mm", part.get("edge_mm"))
        if test["state"] == "unknown" and outside is not None:
            upper = aperture.check(radius, outside, incidence, max_loss=beam.loss)
            if upper["state"] == "fail":
                body_excluded = True
                test.update(
                    state="fail",
                    reason="Even the outside size cannot clear this beam",
                    outside_mm=float(outside),
                )
        if kind == "mirror":
            mounts[sku] = _mounts(part, table, rank)
            if not mounts[sku] and test["state"] == "pass":
                test.update(state="unknown", reason="no matching mirror mount")
        checks[sku] = test

    def key(sku):
        part = table[sku]
        priority = rank.get(sku, len(rank)), _span(part)
        return (priority[::-1] if compact else priority), len(set(part["band_nm"])), sku

    passing = sorted((k for k, v in checks.items() if v["state"] == "pass"), key=key)
    pending = sorted((k for k, v in checks.items() if v["state"] == "unknown"), key=key)
    sku = passing[0] if passing else None
    unresolved = pending or not checks or body_excluded
    state = "pass" if sku else "unknown" if unresolved else "fail"
    summary = {"state", "reason", "margin_mm", "clear_mm", "outside_mm"}
    evidence = dict(
        state=state,
        sku=sku,
        kind=kind,
        distance_mm=float(distance),
        radius_mm=radius,
        incidence_deg=incidence,
        clear_mm=float(table[sku]["clear_mm"]) if sku else None,
        candidates={
            key: {k: v for k, v in item.items() if k in summary} for key, item in checks.items()
        },
    )
    if sku:
        evidence.update(checks[sku])
        if kind == "mirror":
            evidence.update(mount=mounts[sku][0], mount_options=mounts[sku])
    else:
        reason = "no usable projected aperture" if checks else "no catalog match"
        if body_excluded:
            reason = "No eligible catalog body. A larger component needs independent verification."
        evidence["reason"] = "unverified clear aperture or mount" if pending else reason
    return evidence, passing, pending


def _component(name, kind, result, table, filters):
    evidence, allowed, pending = result
    sku = evidence["sku"]
    return dict(
        instance=name,
        kind=kind,
        sku=sku,
        options=allowed,
        unverified_options=pending,
        source=table[sku]["source"] if sku else None,
        brand="LBTEK",
        filters=filters,
        status="candidate" if sku else "unresolved",
        aperture={k: v for k, v in evidence.items() if k != "candidates"},
    )


def _sizes(n, gates, steer, wave, table, defaults, overrides):
    """Start compact. User-supplied envelope sizes act as lower bounds."""
    sizes = {}
    compact = dict(defaults)
    for kind in ("hwp", "mirror", "pbs"):
        options = select(kind, wave)
        if options:
            compact[kind] = _envelope(min((table[k] for k in options), key=_span), defaults)

    def reserve(name, kind):
        supplied = overrides.get(name, overrides.get(kind, (0, 0)))
        sizes[name] = _maximum(supplied, compact[kind])

    reserve("IN", "source")
    reserve("TURN", "mirror")
    for i in range(1, n + 1):
        if i < n:
            reserve(f"H{i}", "hwp")
            reserve(f"P{i}", "pbs")
        if gates:
            reserve(f"G{i}H", "hwp")
            reserve(f"G{i}P", "pbs")
            reserve(f"D{i}", "dump")
        if steer:
            reserve(f"M{i}a", "mirror")
            reserve(f"M{i}b", "mirror")
        reserve(f"F{i}", "coupler")
    return sizes


def _reserve(sizes, overrides, gap):
    out = {}
    for key, size in sizes.items():
        if not key.startswith("G"):
            out[key] = size
        elif key.endswith("H"):
            gate = key[:-1]
            cube = sizes[gate + "P"]
            envelope = [cube[0] + 2 * (size[0] + gap), max(cube[1], size[1])]
            out[gate] = _maximum(envelope, overrides.get(gate, overrides.get("gate", (0, 0))))
    return out


def _mount(name, evidence, table):
    sku = evidence.get("mount")
    row = table[sku] if sku else {}
    result = dict(
        instance=name + "Mount",
        kind="mount",
        sku=sku,
        options=evidence.get("mount_options", []),
        diameter_mm=float(row["diameter_mm"]) if sku else None,
        brand=row.get("brand"),
        source=row.get("source"),
        status="candidate" if sku else "unresolved",
    )
    if "proxy_sku" in row:
        result.update(proxy=row["proxy_sku"], proxy_verified=False, status="proxy")
    return result


def provisional_mount(name, mirror, table, rank):
    """Apply the same mount policy before and after a beam profile is known."""
    options = _mounts(table[mirror], table, rank) if mirror else []
    evidence = dict(mount=options[0] if options else None, mount_options=options)
    return _mount(name, evidence, table)


def place(n, gates, steer, beam, launch_mw, rank, defaults, options, budget, *, compact=False):
    """Iterate projected aperture and conservative sizes until the layout is stable."""
    table = catalog()
    overrides = options.get("sizes", {})
    gap = float(options.get("gap_mm", 3))
    sizes = _sizes(n, gates, steer, beam.wave, table, defaults, overrides)
    report = dict(
        state="unknown",
        model=beam.model,
        factor=aperture.factor(beam.loss),
        max_loss=float(beam.loss) if beam.loss is not None else None,
        scope="Centered nominal surfaces only. Loss bounds apply per surface.",
        envelopes="Planning estimates scaled by optic format. Mounted dimensions unverified.",
        stations={},
        unverified=[],
        failed=[],
        passes=0,
        layout_stable=False,
        compact_fallback=compact,
        manufacturing_released=False,
    )
    spent = 0
    while spent < budget:
        # Each update only grows a station to one of finitely many catalog sizes.
        request = dict(options, sizes=_reserve(sizes, overrides, gap))
        coarse = fanout_layout(
            n, independent=gates, steering=steer, budget=budget - spent, **request
        )
        spent += coarse["evaluated"]
        if coarse["state"] != "pass":
            return dict(coarse, evaluated=spent), {}, report
        nodes, edges, distance, incoming, outgoing = _details(coarse, sizes, gap, beam)
        inventory, stations = {}, {}
        grew = False
        for name, node in nodes.items():
            kind = "coupler" if name == "IN" else node["kind"]
            angle = _incidence(name, incoming, outgoing) if kind == "mirror" else 0
            filters = {}
            if kind == "dump":
                filters.update(operation="CW", min_max_power_w=launch_mw / 1000)
            result = _choose(kind, distance[name], angle, beam, table, rank, filters, compact)
            stations[name] = evidence = result[0]
            evidence["size_mm"] = node["size_mm"]
            entry = _component(name, kind, result, table, filters)
            inventory[name] = entry
            if kind == "mirror":
                inventory[name + "Mount"] = _mount(name, evidence, table)
            possible = entry["options"] or entry["unverified_options"]
            if possible:
                minimum = _envelope(table[possible[0]], defaults)
                enlarged = _maximum(sizes[name], minimum)
                if enlarged != sizes[name]:
                    grew = True
                    sizes[name] = enlarged
        report.update(
            passes=report["passes"] + 1,
            stations=stations,
            unverified=[k for k, s in stations.items() if s["state"] == "unknown"],
            failed=[k for k, s in stations.items() if s["state"] == "fail"],
        )
        if grew:
            continue
        if report["failed"]:
            report.update(state="fail")
            return dict(state="fail", evaluated=spent, issues=["no usable aperture"]), {}, report
        if spent >= budget:
            break
        # A second, independent XY check uses actual split-gate centres and
        # the maximum optical radius over each drift, including rejected arms.
        final = layout(
            dict(
                board_mm=options["board_mm"],
                gap_mm=gap,
                margin_mm=options.get("margin_mm", 5),
                nodes=list(nodes.values()),
                edges=edges,
                distances=[
                    {"from": f"F{n - 1}", "to": f"F{n}", "distance_mm": options["spacing_mm"]}
                ],
                budget=1,
            )
        )
        spent += final["evaluated"]
        if final["state"] != "pass":
            return dict(final, evaluated=spent), {}, report
        report.update(state="unknown" if report["unverified"] else "pass", layout_stable=True)
        coarse.update(
            parts=final["parts"],
            routes=final["routes"],
            evaluated=spent,
            review=["Mounted envelopes and physical apertures require assembly verification."],
        )
        return coarse, inventory, report
    return dict(state="unknown", issues=["layout budget exhausted"], evaluated=spent), {}, report
