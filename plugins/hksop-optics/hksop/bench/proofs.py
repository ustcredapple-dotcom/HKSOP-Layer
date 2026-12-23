"""Explicit conditions, adjustment authority and unresolved transfer requirements."""

import math

from hksop.language import core
from hksop.library import mounts

from .intent import add, axis, dot, reflect, scale, turn
from .native import normal_for


def cross(a, b):
    x, y, z = a
    p, q, r = b
    return y * r - z * q, z * p - x * r, x * q - y * p


def derivative(k, n, rotation):
    dn = cross(rotation, n)
    return add(scale(n, -2 * dot(k, dn)), dn, -2 * dot(k, n))


def steering(m, board):
    """Differentiate both reflections, including the moving hit on mirror two."""
    row = m.arms[board]
    first, second = row["pair"]
    p, q = [m.stations[k]["center_mm"] for k in row["pair"]]
    source = m.stations[row["source"]]["center_mm"]
    a = axis(source, p)
    b = axis(p, q)
    c = axis(q, row["port_mm"])
    n1 = normal_for(m, first, a, b)
    n2 = normal_for(m, second, b, c)
    core.check(
        math.dist(reflect(a, n1), b) < 1e-6 and math.dist(reflect(b, n2), c) < 1.0e-6,
        "Mirror frame is inconsistent at " + board,
    )
    left, right = math.dist(p, q), math.dist(q, row["port_mm"])
    axes = [(0, 0, 1), turn(n1), (0, 0, 1), turn(n2)]
    columns = []
    for i, rot in enumerate(axes):
        if i < 2:
            dk = derivative(a, n1, rot)
            offset = scale(add(dk, b, -dot(n2, dk) / dot(n2, b)), left)
            out = reflect(dk, n2)
        else:
            offset = (0, 0, 0)
            out = derivative(b, n2, rot)
        displacement = add(offset, out, right)
        columns.append(
            [
                dot(displacement, turn(c)) * 0.001,
                displacement[2] * 0.001,
                dot(out, turn(c)),
                out[2],
            ]
        )
    fields = dict(dx="um", dh="um", da="urad", db="urad")
    controls = [tag + "_" + axis for tag in (first, second) for axis in ("yaw", "pitch")]
    expr = {}
    for field, values in zip(fields, zip(*columns, strict=True), strict=True):
        terms = [
            ["scale", v, "urad", fields[field], "@" + ctrl]
            for v, ctrl in zip(values, controls, strict=True)
        ]
        expr["AtPort." + field] = ["+", ["+", *terms[:2]], ["+", *terms[2:]]]
    spec = dict(
        format=core.FORMAT,
        id=board,
        root="Pair",
        mode="candidate",
        vectors=dict(AtPort={}),
        units=fields,
        factors={
            k: dict(
                role="control",
                unit="urad",
                value=0,
                range=[-1, 1],
                note="Local sensitivity only. Physical travel unknown.",
            )
            for k in controls
        },
        maps=dict(Pair={"in": [], "out": ["AtPort"], "op": "expr", "expr": expr}),
        constraints=[dict(use="target", lhs=k, cmp="==", rhs=0) for k in expr],
    )
    return mounts.exact(dict(document=spec)), dict(
        columns=columns,
        columns_by=controls,
        rows=fields,
        mirror_spacing_mm=left,
        after_pair_mm=right,
        point_mm=row["port_mm"],
        axis=c,
        travel_verified=False,
        scope="First-order ideal unloaded mirror response at the arm port. No measured motion or power guarantee.",
    )


def meter_conditions(m):
    return {
        name: dict(
            **row,
            follow_up="With other feeds blocked, measure the individual exit after the second mirror, then remove the meter and repeat at the common interface.",
            monitors="Conditional polarization-selective tap, upstream of mirror 2, relay, combiner and common losses",
            requires=[
                "Known stable input polarization and split ratio for each wavelength",
                "Detector response, background, aperture, bandwidth and saturation",
                "Measure each downstream transmission before inferring delivered power",
            ],
            transfer="signal = offset + responsivity * tap_fraction * power_at_splitter",
            delivered_power="(signal - offset) * transmission_to_target / (responsivity * tap_fraction)",
            calibration=None,
            measured_power=None,
        )
        for name, row in m.arms.items()
    }


def corrections(m, order, real):
    """Specify the missing optics at the responsible station. Never add it to the forward trace."""
    missing = {r["source"] for r in real["comparisons"] if not r["satisfied"]}
    requirements = {}
    for path in order:
        g = path["goal"]
        residual = sorted(g.port + "." + k for k in g.v if g.port + "." + k in missing)
        if not residual:
            continue
        responsible = next(
            (k for k, _ in path["visits"] if m.stations.get(k, {}).get("kind") == "aom"),
            None,
        )
        if path["start"]:
            responsible = path["visits"][1][0]
        if not responsible:
            continue
        by_mode = {}
        for field, desired in g.modes().items():
            if not any(g.port + "." + field + s in missing for s in ("Re", "Im")):
                continue
            # Back-propagate the requirement and nominal output to the same
            # station. A real, positive magnification and effective offset
            # describe the needed mode, not an available optical part.
            out = real["outputs"][g.port]
            actual = complex(float(out[field + "Re"]), float(out[field + "Im"]))
            current = actual
            goal = desired
            for (key, p), (_, q) in reversed(list(zip(path["visits"], path["visits"][1:]))):
                length = math.dist(p, q)
                power = path["powers"].get(key, 0)
                goal = 1 / (1 / (goal - length) + power)
                current = 1 / (1 / (current - length) + power)
                if key == responsible:
                    break
            ratio = goal.imag / current.imag
            drift = goal.real - ratio * current.real
            core.check(
                ratio > 0 and abs(current * ratio + drift - goal) < 1e-6,
                "Invalid residual mode specification",
            )
            by_mode[field] = dict(
                nominal_output_mm=[actual.real, actual.imag],
                target_mm=[desired.real, desired.imag],
                nominal_at_station_mm=[current.real, current.imag],
                required_at_station_mm=[goal.real, goal.imag],
                magnification=math.sqrt(ratio),
                effective_drift_mm=drift,
            )
        requirements[g.port] = dict(
            station=responsible,
            fields=residual,
            axes=by_mode,
            requirement="Order- or colour-selective transfer before the named station. Preserve the chief ray and the other channel.",
            mapping="q_required = magnification^2 * q_nominal + effective_drift_mm",
            implemented=False,
        )
    return requirements


def prescriptions(model, machine, links, corrections):
    """Route prescription failures into the same inventory as the mechanical gaps."""
    from .units import kit

    stations = machine["stations"]
    details = {
        k: dict(inputs=[], lenses=[], corrections={}, orders=links["rf"].get(k, {}))
        for k in stations
    }
    for port, row in links["routes"].items():
        for name, power in row["powers_per_mm"].items():
            details[name]["lenses"].append(
                dict(
                    port=port,
                    power_per_mm=power,
                    focal_length_mm=1 / power if power else None,
                )
            )
    for port, item in corrections.items():
        details[item["station"]]["corrections"][port] = item
    for ray in machine["beams"]:
        p, q = ([float(v) for v in ray[key]] for key in ("start_mm", "end_mm"))
        for k, point in ((ray["from"], p), (ray["to"], q)):
            if k not in stations:
                continue
            row = stations[k]
            dist = math.dist(point, row["center_mm"])
            normal = links["normals"].get(k)
            # Projection onto a circular face at oblique incidence. For cubes
            # and lenses a diameter alone is just a preliminary lower bound.
            projection = abs(dot(axis(p, q), normal)) if normal is not None else 1.0
            radius = float(ray["radius_mm"])
            major = radius / max(projection, 1.0e-9)
            details[k]["inputs"].append(
                dict(
                    segment=ray["id"],
                    offset_mm=dist,
                    projection=projection,
                    footprint_radius_mm=major,
                    required_radius_mm=major + dist,
                )
            )
    for k, row in stations.items():
        record = row.get("record")
        slots = (kit(record).get("opticalSlots") or []) if record else []
        diameters = [float(x["diameterMm"]) for x in slots if "diameterMm" in x]
        dia = max(diameters, default=float(row.get("diameter_mm", 0)))
        item = details[k]
        required = 2 * max((v["required_radius_mm"] for v in item["inputs"]), default=0.0)
        limit = bool(dia and required > dia + 0.00001)
        item.update(
            nominal_diameter_mm=dia or None,
            required_diameter_mm=required,
            possible_clipping=limit,
            clear_aperture_confirmed=False,
        )
        gaps = []
        if limit:
            gaps.append(f"Check footprint {required:.6f} mm against nominal diameter {dia:.6f} mm")
        if item["corrections"]:
            gaps.append("Unmatched shared mode. Preserve the other visits and chief ray")
        if gaps or item["orders"]:
            data = {k: v for k, v in item.items() if v}
            row["intent"] = " ".join([row.get("intent", ""), core.dumps(data)]).strip()
            if gaps:
                row["reason"] = ". ".join(filter(None, [row.get("reason", ""), *gaps]))
    return details


def meter_paths(model):
    """Check that the actual PBS clock sends a reflected sample to this detector."""
    data = meter_conditions(model)
    for name, row in data.items():
        a = model.stations[row["pair"][0]]["center_mm"]
        b, c = row["monitor_geometry"]
        v = axis(a, b)
        q = axis(b, c)
        n = normal_for(model, row["tap"], v, q)
        error = math.dist(reflect(v, n), q)
        core.check(error < 1.0e-6, "Tap misses the modeled sensor at " + name)
        row.update(path_direction=q, diagonal_normal=n, specular_error=error)
    return data
