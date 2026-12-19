"""Compile an intent with explicit libraries and a bounded physical domain."""

from fractions import Fraction as Q

from hksop.language import core
from hksop.language.compiler import compose
from hksop.language.core import check
from hksop.library import aom, kits, models
from hksop.library.models import MODELS


def validate_observations(doc):
    """Reject future controls or noise, even behind intermediate optical ports."""
    if "contract" not in doc:
        return
    dependencies = {}

    def deps(term):
        if isinstance(term, list) and term[0] != "lit":
            terms = term[4:] if term[0] == "scale" else term[1:]
            return set().union(*(deps(t) for t in terms))
        if isinstance(term, str):
            if term.startswith("@"):
                return {term[1:]}
            if term not in dependencies:
                raise core.Unknown("unbound observation: " + term)
            return dependencies[term]
        return set()

    for v in doc["maps"][doc["root"]]["in"]:
        for field, term in doc["vectors"][v].get("v", {}).items():
            dependencies[v + "." + field] = deps(term)
    for key in core.validate(doc, resolved=True):
        for ref, term in doc["maps"][key]["expr"].items():
            dependencies[ref] = deps(term)
    for term in doc["contract"]["observe"]:
        bad = sorted(k for k in deps(term) if doc["factors"][k]["role"] in ("control", "noise"))
        check(not bad, "observation depends on later control/noise: " + str(bad))


def optical_ports(compiled):
    """Identify physical states and prevent reuse of the same power channel."""
    ports, consumed = {}, set()
    bindings = compiled.get("meta", {}).get("resolution", {}).get("bindings", {})
    for name, entry in bindings.items():
        if entry["op"] not in models.OPS:
            continue
        stage = compiled["maps"][name]
        fields = entry["params"]["fields"]
        if "power" in fields:
            # A single splitter can have multiple outputs. Two independent
            # consumers cannot each take the full incident beam.
            for port in stage["in"]:
                check(
                    port not in consumed,
                    f"Shared optical power at {port} needs an explicit splitter",
                )
                consumed.add(port)
        for port in stage["in"] + stage["out"]:
            ports[port] = fields
    return ports


def validate_rf_maps(doc):
    """Require shared settings on repeat passes and a known incident wavelength."""
    bindings = doc.get("meta", {}).get("resolution", {}).get("bindings", {})
    stages = {k: b["params"] for k, b in bindings.items() if b["op"] == "bench_aom_rf"}
    if not stages:
        return
    factors = doc.get("factors", {})
    maps = doc["maps"]
    # Follow the actual generating expressions. Port assertions constrain a
    # result but cannot supply the wavelength of an otherwise unknown beam.
    waves = {
        port + ".lambda": doc["vectors"][port].get("v", {}).get("lambda")
        for port in maps[doc["root"]]["in"]
    }
    for stage in maps.values():
        for ref, term in stage.get("expr", {}).items():
            if ref.endswith(".lambda"):
                waves[ref] = term

    controls_by_device, hardware_by_device, device_by_hardware = {}, {}, {}
    for name, p in stages.items():
        cell = aom.validate(p, factors)
        device = p["device"]
        hardware = maps[name].get("hardware")
        if hardware not in (None, ""):
            core.label(hardware)
            check(hardware == hardware.strip(), "unexpected whitespace in AOM hardware ID")
            check(
                hardware_by_device.setdefault(device, hardware) == hardware
                and device_by_hardware.setdefault(hardware, device) == device,
                "AOM hardware and device IDs must correspond one-to-one",
            )
        controls = (p["rf"], p["drive"])
        check(
            controls_by_device.setdefault(device, controls) == controls,
            "all passes of an AOM must share RF and drive factor IDs",
        )
        value = waves.get(maps[name]["in"][0] + ".lambda")
        while isinstance(value, str) and value in waves:
            value = waves[value]
        if isinstance(value, str) and value.startswith("@"):
            factor = factors[value[1:]]
            value = factor["value"] if factor["role"] == "fixed" else None
        if type(value) not in (int, Q) or value != cell["wave"]:
            raise core.Unknown("AOM calibration does not cover the incident wavelength at " + name)


def compile_case(doc, model_ids=(), catalogs=(), standards=()):
    check(isinstance(model_ids, (list, tuple)), "models should be an array")
    for k in model_ids:
        if k not in MODELS:
            raise core.Unknown("missing physics model " + str(k))
    chosen = [MODELS[k] for k in model_ids]
    compiled = compose(doc, models=chosen, catalogs=catalogs, standards=standards)
    validate_observations(compiled)
    optical_ports(compiled)
    validate_rf_maps(compiled)
    aperture_checks = []
    # Inspect the full allowed interval before using a fixed law for all settings.
    factors = compiled.get("factors", {})
    for name, entry in compiled.get("meta", {}).get("resolution", {}).get("bindings", {}).items():
        if entry["op"] not in models.OPS or entry["op"] == "bench_aom_rf":
            continue
        m = dict(compiled["maps"][name], **entry)
        if entry["op"] == "bench_kit":
            aperture_checks.extend(kits.aperture(m))
        for key in ("eta", "reflectance", "length", "rf", "focal"):
            term = m["params"].get(key)
            if not isinstance(term, str) or not term.startswith("@"):
                continue
            f = factors[term[1:]]
            if f["role"] == "fixed":
                domain = [f["value"]]
            else:
                domain = f.get("choices") or f.get("range")
            if domain is None or any(x is None or x == "*" for x in domain):
                raise core.Unknown("unbounded parameter " + term)
            if key in ("eta", "reflectance"):
                check(min(domain) >= 0 and max(domain) <= 1, "unphysical efficiency range")
            elif key == "focal":
                check(
                    0 not in domain and ("choices" in f or min(domain) * max(domain) > 0),
                    "focal interval intersects zero",
                )
            else:
                check(min(domain) >= 0, "negative length or RF")
    if aperture_checks:
        compiled.setdefault("constraints", []).extend(aperture_checks)
        core.validate(compiled, resolved=True)
    return compiled


def plain(x):
    if isinstance(x, Q):
        return int(x) if x.denominator == 1 else float(x)
    if isinstance(x, dict):
        return {k: plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [plain(v) for v in x]
    return x
