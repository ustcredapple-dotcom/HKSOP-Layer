"""Physical conditions for interpreting formal RF transfer functions."""

from hksop.engine.pipeline import optical_ports
from hksop.engine.polynomial import bounds
from hksop.language import core


def physical_terms(doc, fields):
    """Lift the optical state checks into polynomial inequalities over the sweep."""
    ports = optical_ports(doc)
    refs, inequalities = {}, {}
    for port, keys in ports.items():
        for name in ("power", "lambda", "qIm"):
            if name in keys:
                ref = port + "." + name
                refs[ref] = ref
        if "s1" in keys:

            def square(key):
                term = port + "." + key
                return ["*", term, term]

            margin = square("power")
            for axis in ("s1", "s2", "s3"):
                margin = ["-", margin, square(axis)]
            inequalities["~polarization/" + port] = margin
    for field in fields:
        port, key = field.split(".")
        if key in ("power", "freqShift"):
            ref = port + ".power"
            refs[ref] = ref
    return list(refs), inequalities


def verify_states(polys, box, refs, inequalities):
    """Throw Unknown if any physical inequality cannot be guaranteed."""
    powers = {}
    for name in [*refs, *inequalities]:
        lo, hi, _ = bounds(polys[name], box)
        if lo < 0 or (lo == 0 and name.endswith((".lambda", ".qIm"))):
            raise core.Unknown("cannot certify a physical state throughout the sweep at " + name)
        if name.endswith(".power"):
            powers[name] = [lo, hi]
    return powers


def observable(rows, powers):
    """The formal frequency remains in the equations even if the order is dark."""
    for name, row in rows.items():
        if name.endswith(".freqShift"):
            lo, hi = powers[name.split(".")[0] + ".power"]
            row["requires_positive_power"] = lo == 0
            if hi == 0:
                row.update(tunable=False, range=None, availability="dark")


def illumination(polys, powers, ranges, box, point):
    """A requested optical frequency needs simultaneous positive power."""
    for name in ranges:
        if not name.endswith(".freqShift"):
            continue
        ref = name.split(".")[0] + ".power"
        lo, hi = powers[ref]
        if hi == 0 or (ref in ranges and ranges[ref][0] == 0):
            return dict(state="fail", reason="frequency undefined on a dark output: " + ref)
        if lo > 0 or (ref in ranges and ranges[ref][0] > 0):
            continue
        # For frequency-only queries try keeping all unused controls at the
        # nominal point or an endpoint. They do not affect the queried image.
        axes = {i for k in ranges for key in polys[k] for i, v in enumerate(key) if v}
        for settings in (point, tuple(a for a, b in box), tuple(b for a, b in box)):
            restricted = tuple(
                span if i in axes else (x, x) for i, (span, x) in enumerate(zip(box, settings))
            )
            if all(
                bounds(polys[k.split(".")[0] + ".power"], restricted)[0] > 0
                for k in ranges
                if k.endswith(".freqShift") and k.split(".")[0] + ".power" not in ranges
            ):
                break
        else:
            return dict(
                state="unknown", reason="positive power not proved across the frequency range"
            )
    return None
