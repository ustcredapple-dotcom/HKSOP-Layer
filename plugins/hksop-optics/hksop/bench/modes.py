"""One input mode per physical feed and colour. Propagate it through all visits."""

import math

from hksop.language import core
from hksop.library import mounts

from .paths import waist


def move(q, distance, power):
    return 1 / (1 / q - power) + distance


def inverse(path):
    q = path["goal"].modes()
    for (key, a), (_, b) in reversed(list(zip(path["visits"], path["visits"][1:]))):
        length = math.dist(a, b)
        power = path["powers"].get(key, 0)
        q = {k: 1 / (1 / (v - length) + power) for k, v in q.items()}
    return q


def required_envelope(q, z, wave, fallback):
    if not q:
        return fallback
    return 0.1 + 1.5 * max(waist(wave, v + t) for v in q.values() for t in (0, z))


def prepare(model, *, radius=1.5):
    """Size each beam tube from the maximum of both endpoints in each principal plane."""
    core.check(radius > 0 and math.isfinite(radius), "A positive trial radius is needed")
    feeds = {}
    at_target = {}
    exits = {}
    segments = []
    radii = {}
    modes = {}
    order = sorted(
        model.trains,
        key=lambda t: (t["start"] is not None, t["goal"].v.get("freqShift", 0) != 0),
    )
    for index, path in enumerate(order, 1):
        goal = path["goal"]
        src = path["visits"][0][0]
        if parent := path["start"]:
            q = at_target[parent]
            source = exits[parent]
        else:
            source = src, goal.wavelength
            if source not in feeds:
                feeds[source] = inverse(path)
            q = feeds[source]
        exits[goal.port] = source
        core.check(
            set(goal.modes()) <= set(q),
            "Need the input mode for every physically shared visit",
        )
        path["source"] = source
        path["mode_in"] = q
        ids = []
        for i, ((key, a), (stop, b)) in enumerate(zip(path["visits"], path["visits"][1:]), 1):
            length = math.dist(a, b)
            power = path["powers"].get(key, 0)
            q = {k: move(v, 0, power) for k, v in q.items()}
            r = required_envelope(q, length, goal, radius)
            name = f"Route{index:03d}_{i:02d}"
            row = dict(id=name, to=stop, start_mm=a, end_mm=b, radius_mm=r, **{"from": key})
            radii[name] = dict(
                port=goal.port,
                wavelength_nm=goal.wavelength,
                basis="Gaussian, 1.5 w + 0.1 mm" if q else "assumed radius, no q provided",
            )
            ids.append(name)
            segments.append(row)
            q = {k: v + length for k, v in q.items()}
            if key in model.stations and model.stations[key]["kind"] == "pbs":
                modes[key] = (
                    goal,
                    path["source"],
                    {k: v - length for k, v in q.items()},
                )
        path["edges"] = ids
        at_target[goal.port] = q
    for i, ((key, a), (sensor, b)) in enumerate(model.meters, 1):
        goal, _, q = modes[key]
        r = required_envelope(q, math.dist(a, b), goal, radius)
        name = f"Monitor{i:03d}"
        radii[name] = dict(
            port=goal.port,
            wavelength_nm=goal.wavelength,
            basis="tap, same mode" if q else "tap, assumed radius",
        )
        segments.append(
            dict(id=name, to=sensor, start_mm=a, end_mm=b, radius_mm=r, **{"from": key})
        )
    machine = dict(boards=model.boards, stations=model.stations, ports=model.ports, beams=segments)
    return mounts.exact(machine), radii, order
