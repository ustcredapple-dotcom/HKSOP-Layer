"""Engineering preconditions on each physical input, independent of planning and CAD."""

from math import acos, cos, degrees, fsum, hypot, radians

from hksop.language import core
from hksop.library import aperture, catalog, kits


def tighter(*limits):
    values = [v for v in limits if v is not None]
    for value in values:
        aperture.factor(value)
    return min(values, default=None)


def spot(vector, explicit=None, fallback=None):
    """q is local. A declared local minimum can enlarge it, never shrink it."""
    if "qRe" in vector or "qIm" in vector:
        return max(aperture.radius_mm(vector), float(explicit or 0)), "q"
    if explicit is not None and (fallback is None or explicit >= fallback):
        return float(explicit), "map"
    if fallback is not None:
        return float(fallback), "envelope"
    return None, "missing"


def incidence(normal, incoming):
    cosine = abs(fsum(float(a) * float(b) for a, b in zip(normal, incoming, strict=True)))
    return degrees(acos(min(1.0, cosine)))


def inputs(mapping, vector, factors, *, fallback=None, angle=None, clear_mm=None, max_loss=None):
    """Resolve independent incident size, pose, catalog and stop evidence."""
    p = mapping["params"]
    flags = p.get("aperture", {})
    op = mapping["op"]
    local = flags.get("radius_mm")
    if p.get("beam_radius_um"):
        local = max(local or 0, p["beam_radius_um"] / 1000)
    w, source = spot(vector, local, fallback)
    center = p.get("center_um", [0, 0])

    def fixed(value):
        return (
            factors[value[1:]]["value"]
            if isinstance(value, str) and value.startswith("@")
            else value
        )

    delta = [
        float(vector.get(k, 0)) - float(fixed(v)) for k, v in zip(("dx", "dh"), center, strict=True)
    ]
    offset = hypot(*delta) / 1000 + float(flags.get("offset_mm", 0))
    loss = tighter(flags.get("max_loss"), max_loss)
    widths = [float(v) for v in (clear_mm, flags.get("clear_mm")) if v is not None]
    key = (mapping.get("hardware") or "").split("/", 1)[0]
    part = catalog.lookup(key) if key else None
    if part and part.get("clear_mm") is not None:
        widths.append(float(part["clear_mm"]))
    declared = flags.get("incidence_deg")
    housing = None
    if op == "bench_kit":
        kit = kits.get(p["kit"])
        housing = kit.get("housing_radius_mm")
        if kit["normal"] is not None:
            angle = incidence(kit["normal"], kit["incident"])
            if kit["aperture_mm"] is not None:
                widths.append(float(kit["aperture_mm"]))
        else:
            angle = 0
    if angle is not None and declared is not None:
        core.check(
            abs(float(declared) - angle) < 1e-6,
            "Declared incidence conflicts with mounted geometry",
        )
    if angle is None:
        angle = declared
    if housing is not None:
        # A housing limit is already perpendicular to the beam.
        widths.append(2 * float(housing) / max(1.0e-16, cos(radians(angle))))
    return dict(
        radius_mm=w,
        clear_mm=min(widths, default=None),
        incidence_deg=angle,
        max_loss=loss,
        offset_mm=offset,
    ), source


def screen(part, inputs, *, installed=False):
    """Never substitute a lens barrel, thread or nominal outside diameter for clear glass."""
    limits = [v for v in (part.get("clear_mm"), inputs.get("clear_mm")) if v is not None]
    decision = aperture.check(**dict(inputs, clear_mm=min(limits, default=None)))
    decision["clear_source"] = "catalog" if part.get("clear_mm") is not None else "declared"
    outside = part.get("diameter_mm", part.get("edge_mm"))
    if (
        outside
        and inputs.get("clear_mm")
        and inputs["clear_mm"] > outside
        and part.get("clear_mm") is None
    ):
        decision.update(state="fail", reason="Claimed aperture exceeds outside size")
    elif not installed and part.get("clear_mm") is None:
        decision.update(state="unknown", reason="No catalog clear aperture for this candidate")
    angle = decision.get("incidence_deg")
    if "aoi_deg" in part and angle is not None:
        lo, hi = part["aoi_deg"]
        if not lo <= angle <= hi:
            decision.update(state="fail", reason="Incidence outside catalog range")
    return decision


def inspect(mapping, vector, factors, **evidence):
    try:
        args, source = inputs(mapping, vector, factors, **evidence)
    except core.Unknown as e:
        return dict(state="unknown", reason=str(e))
    sku = (mapping.get("hardware") or "").split("/", 1)[0]
    part = catalog.lookup(sku) if sku else None
    decision = screen(part, args, installed=True) if part else aperture.check(**args)
    return dict(decision, radius_source=source)


def visits(compiled, vectors):
    """Record unresolved stops as such. Free space has no finite entrance stop."""
    decisions = {}
    for name, spec in compiled.get("meta", {}).get("resolution", {}).get("bindings", {}).items():
        op = spec["op"]
        if not op.startswith("bench_") or op == "bench_space":
            continue
        node = compiled["maps"][name]
        port = node["in"][0]
        item = inspect(
            dict(spec, hardware=node.get("hardware")), vectors[port], compiled.get("factors", {})
        )
        station = node.get("hardware") or name
        if op == "bench_kit":
            station = station.rsplit("/", 1)[-1]
        if item["state"] == "unknown" and item.get("radius_mm") is None:
            item = dict(state="unknown", reason=item.get("reason", "Missing beam radius"))
        decisions[name] = dict(item, port=port, station=station)
    return decisions
