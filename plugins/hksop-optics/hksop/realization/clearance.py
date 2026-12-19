"""Evaluate each realized entrance and bound the free-space tubes sent to CAD."""

import math

from hksop.engine import entrance
from hksop.language import core
from hksop.library import aperture, catalog


def radii(setup, trace):
    fallback = setup.get("beam_radius_mm")
    if fallback is not None:
        core.check(core.number(fallback) > 0, "Expected positive beam_radius_mm")
    radii = {}
    for port, v in trace["vectors"].items():
        w, _ = entrance.spot(v, fallback=fallback)
        if w is None:
            raise core.Unknown(
                "Need local q and wavelength or a conservative beam_radius_mm at " + port
            )
        radii[port] = w
    return radii


def evaluate(model, document, trace, setup, selected):
    """Constrain real stops even if an input graph did not specify nominal apertures."""
    table = catalog.catalog()
    factors = document.get("factors", {})
    limits = {}
    global_loss = setup.get("max_loss")
    base_factor = aperture.factor(global_loss)
    radii_by_port = radii(setup, trace)
    checks = {}
    for row in model["stations"]:
        registration = row["optical"]
        station = row["id"]
        audits = {r["map"]: r["sku"] for r in row["catalog_checks"]}
        for name in row["maps"]:
            node = document["maps"][name]
            port = node["in"][0]
            sku = selected.get(station, {}).get("sku") or audits.get(name)
            args, source = entrance.inputs(
                node,
                trace["vectors"][port],
                factors,
                fallback=setup.get("beam_radius_mm"),
                angle=row["incidence_deg"][name],
                clear_mm=2 * registration["clear_radius_mm"] if registration else None,
                max_loss=global_loss,
            )
            # Record the controlling restriction, never use the substrate OD as clear glass.
            item = (
                entrance.screen(table[sku], args, installed=True) if sku else aperture.check(**args)
            )
            checks[name] = dict(item, station=station, sku=sku, port=port, radius_source=source)
            for end in node["in"] + node["out"]:
                limits[end] = max(limits.get(end, base_factor), aperture.factor(args["max_loss"]))
                radii_by_port[end] = max(radii_by_port[end], args["radius_mm"])
    model["apertures"] = checks
    for beam in model["beams"]:
        # For homogeneous propagation w(z)^2 is convex. The larger endpoint
        # radius bounds the entire straight segment, including an internal waist.
        a, b = beam["ports"]
        beam["endpoint_radii_mm"] = [radii_by_port[a], radii_by_port[b]]
        beam["clearance_factor"] = max(limits.get(v, base_factor) for v in (a, b))
        beam["radius_mm"] = max(beam["endpoint_radii_mm"]) * beam["clearance_factor"]
        core.check(
            math.isfinite(beam["radius_mm"])
            and min(beam["start_mm"][2], beam["end_mm"][2]) > beam["radius_mm"],
            "Beam envelope strikes board at " + beam["id"],
        )
    return checks


def enforce(checks):
    for key, item in checks.items():
        if item["state"] == "fail":
            raise ValueError(f"{key}: {item.get('reason', 'insufficient projected aperture')}")
    for key, item in checks.items():
        if item["state"] != "pass":
            raise core.Unknown(f"{key}: {item.get('reason', 'missing aperture evidence')}")
