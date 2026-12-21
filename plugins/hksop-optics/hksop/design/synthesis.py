"""Synthesize ideal passive fiber distribution from an intent and board constraints.

Use exact delivered power for allocation. Re-evaluate angles, energy, and local
independence on the compiled graph after placing the actual propagation sections.
"""

from copy import deepcopy
from fractions import Fraction as Q
from math import atan2, degrees, fsum, isfinite, sqrt

from hksop.design import fanout
from hksop.design.document import Design
from hksop.design.layout import _budget, _fanout_inputs, _num, fanout_layout
from hksop.engine.analysis import diagnose
from hksop.engine.coupling import audit
from hksop.engine.pipeline import compile_case, plain
from hksop.engine.point import evaluate
from hksop.language import core
from hksop.library.catalog import catalog, select
from hksop.library.models import UNITS

FIELDS = ["lambda", "power", "s1", "s2", "s3", "dx", "da", "dh", "db"]
DEFAULT_SIZES = {
    "mirror": [36, 36],
    "hwp": [28, 28],
    "gate": [65, 32],
    "source": [34, 32],
    "coupler": [34, 32],
    "dump": [26, 26],
    "pbs": [36, 36],
}


def _half_angle(fraction):
    """Invert sin²(2θ) without subtracting nearly equal angles."""
    return degrees(atan2(sqrt(fraction), sqrt(1 - fraction))) / 2


def _ratios(weights):
    """Requested output powers -> conditional taps. A dark suffix is unconstrained."""
    remaining = sum(weights)
    taps = {}
    for i, weight in enumerate(weights[:-1], 1):
        if remaining:
            taps[f"H{i}"] = weight / remaining
        remaining -= weight
    return taps


def _sequence(req, outputs):
    """Minimize moving axes for an ideal cascade with a common delivery efficiency."""
    if "ratio_scan" not in req:
        return [], set()
    rows = req["ratio_scan"]
    core.check(isinstance(rows, list) and rows, "ratio_scan needs at least one shot")
    shots = []
    for row in rows:
        core.check(isinstance(row, dict) and row.keys() == set(outputs), "Name every ratio output")
        values = [core.number(row[k]) for k in outputs]
        total = sum(values)
        core.check(total > 0 and min(values) >= 0, "Expected nonnegative ratios with positive sum")
        shots.append(([v / total for v in values], _ratios(values)))
    if req["independent_power"]:
        raise core.Unknown(
            "ratio_scan uses a fixed total. Bind separate absolute controls explicitly."
        )

    moving = set()
    for i in range(1, len(outputs)):
        axis = f"H{i}"
        lit = [t[axis] for _, t in shots if axis in t]
        if len(set(lit)) > 1:
            moving.add(axis)
        # Hold across dark shots, including a possible dark start.
        previous = lit[0] if lit else Q(0)
        for _, taps in shots:
            previous = taps.setdefault(axis, previous)
    return shots, moving


def _replay(compiled, names, outputs, shots, moving, available):
    """Lock setup controls once. Re-evaluate every command on that same graph."""
    factors = deepcopy(compiled["factors"])
    axes = {k: names["axis" + k] for k in sorted(moving)}
    locked = {}
    for key, f in factors.items():
        if f["role"] == "control" and key not in axes.values():
            locked[key] = f["value"]
            f.update(role="fixed")
            f.pop("range", None)
            f.pop("choices", None)
    working = dict(compiled, factors=factors)
    rows = []
    for i, (weights, taps) in enumerate(shots, 1):
        values = {k: _half_angle(taps[k]) for k in axes}
        for k, v in values.items():
            factors[axes[k]]["value"] = Q(str(v))
        point = evaluate(working)
        actual = {k: float(point["outputs"][k]["power"]) for k in outputs}
        failed = [j for j, x in enumerate(point["comparisons"]) if not x["satisfied"]]
        if failed:
            return dict(
                nominal="fail",
                shot=i,
                angles_deg=values,
                output_mw=actual,
                failed_comparisons=failed,
            )
        if any(
            abs(actual[k] - float(w * available)) > 1e-12 * float(available)
            for k, w in zip(outputs, weights, strict=True)
        ):
            raise core.Unknown(f"shot {i} could not reproduce the requested ratios")
        rows.append(
            dict(
                shot=i,
                angles_deg=values,
                output_mw=actual,
                dark=[k for k, w in zip(outputs, weights, strict=True) if not w],
            )
        )
    return dict(
        axes=axes,
        locked=locked,
        shots=rows,
        nominal="pass",
        state="unknown",
        scope="Listed shots only. Verify installed axes, timing, walk-off and polarization.",
    )


def _allocate(lower, upper, available, gates):
    """Allocate the available power in equivalent delivered mW."""
    reserve = available - sum(lower)
    if gates:
        # Distribute spare light before attenuation. Bias each gate away from
        # both stops if the declared output bounds leave room.
        weights = [p + reserve / len(lower) for p in lower]
        targets = [(lo + min(w, hi)) / 2 for lo, hi, w in zip(lower, upper, weights)]
        return weights, targets
    if sum(upper) < available:
        return None  # excess light needs a dump
    weights = lower.copy()
    while reserve:
        active = [i for i, value in enumerate(weights) if value < upper[i]]
        step = min(reserve / len(active), min(upper[i] - weights[i] for i in active))
        for i in active:
            weights[i] += step
        reserve -= step * len(active)
    return weights, weights


class _Network:
    """Build each physical instance exactly once, using the placed path lengths."""

    def __init__(self, wave, power, geometry, sku_rank, beam, inventory):
        self.wave = wave
        self.beam = beam
        self.inventory = inventory
        self.table = catalog() if inventory is None else None
        self.fields = FIELDS.copy()
        self.sku_rank = sku_rank
        self.paths = {(r["from"], r["to"]): Q(str(r["length_mm"])) for r in geometry["routes"]}
        self.maps, self.axes, self.parts = {}, {}, []
        self.vectors = {
            "Input": {
                "v": dict(
                    power=power, s1=power, s2=0, s3=0, dx=0, da=0, dh=0, db=0, **{"lambda": wave}
                )
            }
        }
        if beam and beam.q:
            self.fields.extend(("qRe", "qIm"))
            self.vectors["Input"]["v"].update(qRe=beam.q[0], qIm=beam.q[1])

    def choose(self, name, kind, *, adjustable=False, **filters):
        if self.inventory is not None:
            row = self.inventory[name]
            if kind == "mirror":
                self.parts.append(self.inventory[name + "Mount"])
            self.parts.append(row)
            return f"{row['sku']}/{name}" if row["sku"] else name
        if kind in ("hwp", "pbs", "mirror"):
            options = fanout.provisional_options(kind, self.wave, self.table, DEFAULT_SIZES)
        else:
            options = select(kind, self.wave, **filters)
        # Only eligible SKUs can move up. Keep line-specific coatings first
        # among unlisted options, then the original alphabetical SKU order.
        options.sort(
            key=lambda k: (
                self.sku_rank.get(k, len(self.sku_rank)),
                len(set(self.table[k]["band_nm"])),
                k,
            )
        )
        sku = options[0] if options else None
        if kind == "mirror" and adjustable:
            self.parts.append(fanout.provisional_mount(name, sku, self.table, self.sku_rank))
        self.parts.append(
            dict(
                instance=name,
                kind=kind,
                sku=sku,
                options=options,
                source=self.table[sku]["source"] if sku else None,
                brand="LBTEK",
                filters=filters,
                status="candidate" if sku else "unresolved",
            )
        )
        return f"{sku}/{name}" if sku else name

    def add(self, name, operation, src, outputs, hardware=None, **params):
        if self.beam and operation != "space":
            incidence = self.inventory[name]["aperture"]["incidence_deg"]
            params["aperture"] = self.beam.rule(incidence)
        node = {
            "op": "bench_" + operation,
            "in": [src],
            "out": outputs,
            "params": dict(params, fields=self.fields),
        }
        if hardware:
            node["hardware"] = hardware
        self.maps[name] = node
        for key in outputs:
            self.vectors[key] = {}
        return outputs[0]

    def air(self, start, end, src):
        key = start + "_to_" + end
        return self.add(
            "Space_" + key, "space", src, ["Into_" + key], length=self.paths[start, end]
        )

    def plate(self, name, src, fraction):
        key = "axis" + name
        self.axes[key] = dict(
            role="control",
            unit="deg",
            value=Q(str(_half_angle(fraction))),
            range=[0, 45],
            source="Setup interval. Only changing setpoints need an actuator. Verify travel.",
        )
        return self.add(
            name,
            "hwp",
            src,
            [name + "Out"],
            self.choose(name, "hwp"),
            axis="@" + key,
        )

    def pbs(self, name, src):
        outputs = [name + "T", name + "R"]
        self.add(name, "pbs", src, outputs, self.choose(name, "pbs"))
        return outputs

    def mirror(self, name, src, adjustable):
        params = {}
        if adjustable:
            for axis in ("turn", "tilt"):
                key = axis + name
                self.axes[key] = dict(
                    role="control",
                    unit="urad",
                    value=0,
                    range=[-100, 100],
                    source="Assumed alignment travel. Verify locking stability.",
                )
                params[axis] = ["@" + key]
        return self.add(
            name,
            "mirror",
            src,
            [name + "Out"],
            self.choose(name, "mirror", adjustable=adjustable),
            **params,
        )

    def dump(self, name, src, max_mw):
        # Rotating the taps can direct the full launched power into any one dump.
        sink = self.choose(name, "dump", operation="CW", min_max_power_w=max_mw / 1000)
        self.maps["End" + name] = {
            "op": "expr",
            "in": [src],
            "out": [],
            "expr": {},
            "hardware": sink,
        }

    def document(self, outputs):
        self.maps["System"] = {
            "op": "group",
            "in": ["Input"],
            "out": outputs,
            "children": list(self.maps),
        }
        return dict(
            format=core.FORMAT,
            id="PassiveDistribution",
            mode="candidate",
            root="System",
            maps=self.maps,
            vectors=self.vectors,
            factors=self.axes,
        )


def _tree(
    wave,
    power,
    allocation,
    geometry,
    gates,
    steer,
    eta,
    launch_eta,
    sku_rank,
    profile,
    inventory,
    taps,
):
    weights, targets = allocation
    network = _Network(wave, power, geometry, sku_rank, profile, inventory)
    previous = "IN"
    trunk = network.add(
        "IN", "coupler", "Input", ["Launched"], network.choose("IN", "coupler"), eta=launch_eta
    )
    branches = []
    for i in range(1, len(weights)):
        plate, splitter = f"H{i}", f"P{i}"
        take = taps.get(plate, 0)
        rotated = network.plate(plate, network.air(previous, plate, trunk), take)
        trunk, reflected = network.pbs(splitter, network.air(plate, splitter, rotated))
        previous = splitter
        branches.append((splitter, reflected))
    final = network.mirror("TURN", network.air(previous, "TURN", trunk), False)
    branches.append(("TURN", final))

    outputs = []
    for i, (last, beam) in enumerate(branches, 1):
        if gates:
            gate, dump = f"G{i}", f"D{i}"
            fraction = targets[i - 1] / weights[i - 1] if weights[i - 1] else 0
            # Reflected taps arrive as S. The last, transmitted port arrives as P.
            axis_fraction = fraction if i < len(branches) else 1 - fraction
            split = (gate + "H", gate + "P") in network.paths
            plate = gate + "H" if split else gate
            rotated = network.plate(gate + "H", network.air(last, plate, beam), axis_fraction)
            last = gate + "P" if split else gate
            if split:
                rotated = network.air(plate, last, rotated)
            beam, rejected = network.pbs(gate + "P", rotated)
            network.dump(dump, network.air(last, dump, rejected), power * launch_eta)
        if steer:
            for mirror in (f"M{i}a", f"M{i}b"):
                beam = network.mirror(mirror, network.air(last, mirror, beam), True)
                last = mirror
        fiber = f"F{i}"
        outputs.append(
            network.add(
                fiber,
                "coupler",
                network.air(last, fiber, beam),
                [f"Fiber{i}"],
                network.choose(fiber, "coupler"),
                eta=eta,
            )
        )
    return network.document(outputs), network.parts


def _positive(value, name, *, efficiency=False):
    value = core.number(value)
    if _num(value) <= 0 or (efficiency and value > 1):
        raise ValueError(f"{name} must be positive" + (" and at most 1" if efficiency else ""))
    return value


def _requirements(req, n):
    """Validate all inputs even when power alone would exclude a solution."""
    for flag in ("independent_power", "steering"):
        if flag in req and type(req[flag]) is not bool:
            raise ValueError(flag + " must be boolean")
    _budget(req.get("budget", 4096))
    if "sizes" in req and not isinstance(req["sizes"], dict):
        raise ValueError("sizes must be an object")
    _fanout_inputs(
        n,
        req["board_mm"],
        req["spacing_mm"],
        req.get("direction", "+x"),
        req.get("sizes"),
        req.get("output_positions_mm"),
    )
    for name in ("gap_mm", "margin_mm", "radius_mm"):
        if name in req:
            _num(req[name], 0)
    launch = _positive(req.get("input_efficiency", 1), "input_efficiency", efficiency=True)
    delivery = _positive(req.get("coupling_efficiency", 1), "coupling_efficiency", efficiency=True)
    return launch, delivery


def _bounds(doc, outputs):
    """Necessary, unwrapped scalar bounds only. Recheck every original rule later."""
    ports = {key + ".power": i for i, key in enumerate(outputs)}
    lower = [Q(0)] * len(outputs)
    upper = [None] * len(outputs)

    def add(field, cmp, value, tol):
        if not isinstance(field, str) or field not in ports:
            return
        if isinstance(value, str) and value.startswith("@"):
            f = doc["factors"][value[1:]]
            value = f["value"] if f["role"] == "fixed" else None
        if type(value) not in (int, Q):
            return
        i = ports[field]
        if cmp in (">=", "=="):
            lower[i] = max(lower[i], Q(value) - tol)
        if cmp in ("<=", "=="):
            hi = Q(value) + tol
            upper[i] = hi if upper[i] is None else min(upper[i], hi)

    reverse = {"==": "==", ">=": "<=", "<=": ">="}
    for rule in doc.get("constraints", []):
        if rule.get("period") is not None:
            continue
        left, right, tol = rule["lhs"], rule["rhs"], rule.get("tol", 0)
        add(left, rule["cmp"], right, tol)
        add(right, reverse[rule["cmp"]], left, tol)
    for key in outputs:
        add(key + ".power", "==", doc["vectors"][key].get("v", {}).get("power"), 0)
    return lower, upper


def _independent(doc, r, names, gates):
    """Require a separate, interior, nonzero scalar power control per fiber."""
    n = len(r["rows"])
    if not gates or r["rank"] != n or any(v != 1 for v in r["while_others_held"].values()):
        return False
    for i in range(n):
        k = names[f"axisG{i + 1}H"]
        j = r["controls"].index(k)
        if not 0 < r["operating_point"][k] < 45:
            return False
        for row, gains in enumerate(r["J"]):
            if (abs(gains[j]) > r["rank_tolerance"]) != (row == i):
                return False

    # Diagnostic rank is unconstrained. Do not infer two-sided freedom through
    # an active domain/window boundary involving any output.
    def has_output(x):
        if isinstance(x, list):
            return x[0] != "lit" and any(has_output(v) for v in x[1:])
        return isinstance(x, str) and x.split(".")[0] in doc["maps"][doc["root"]]["out"]

    for rule, result in zip(doc.get("constraints", []), r["point"]["comparisons"]):
        if rule["use"] not in ("window", "domain") or not (
            has_output(rule["lhs"]) or has_output(rule["rhs"])
        ):
            continue
        delta, tol = result["residual"], rule.get("tol", 0)
        if delta is None or {"==": abs(delta), "<=": delta, ">=": -delta}[rule["cmp"]] >= tol:
            return False
    return True


def _balance(compiled, r, names, outputs, gates, power, lower):
    """Read the evaluated sections, not the settings requested by the allocator."""
    ports = r["point"]["vectors"]
    maps = compiled["maps"]

    def incoming(key):
        return float(ports[maps[names[key]]["in"][0]]["power"])

    launched = float(ports[names["Launched"]]["power"])
    values = {k: float(ports[k]["power"]) for k in outputs}
    incident = {k: incoming(f"F{i}") for i, k in enumerate(outputs, 1)}
    dumps = {k: incoming(f"EndD{i}") if gates else 0.0 for i, k in enumerate(outputs, 1)}
    losses = {k: incident[k] - values[k] for k in outputs}
    residual = launched - fsum([*values.values(), *dumps.values(), *losses.values()])
    return dict(
        input_mw=float(power),
        launched_mw=launched,
        input_loss_mw=float(power) - launched,
        pre_coupler_mw=incident,
        dump_mw=dumps,
        coupling_loss_mw=losses,
        output_total_mw=fsum(values.values()),
        residual_mw=residual,
        minimum_common_eta=float(sum(lower)) / launched,
    )


def _sku_rank(order):
    if not isinstance(order, list):
        raise ValueError("sku_order must be a list of SKU strings")
    if not order:
        return {}
    table = catalog()
    rank = {}
    for index, sku in enumerate(order):
        if not isinstance(sku, str) or sku not in table:
            raise ValueError(f"sku_order[{index}] must be a catalog SKU")
        if sku in rank:
            raise ValueError(f"sku_order[{index}] is a duplicate SKU")
        rank[sku] = index
    return rank


def _intent(spec):
    core.keys(spec, "document requirements", "sku_order")
    sku_rank = _sku_rank(spec.get("sku_order", []))
    try:
        original = Design(spec["document"], spec["requirements"])
    except (KeyError, AttributeError, IndexError, TypeError, OverflowError) as exc:
        raise ValueError("malformed document or requirements") from exc
    doc, req = original.document, original.requirements
    root = doc["maps"][doc["root"]]
    if (
        root["op"] != "unknown"
        or len(root["in"]) != 1
        or not 2 <= len(root["out"]) <= 32
        or len(doc["maps"]) != 1
        or doc.get("contract")
        or doc["mode"] == "record"
        or root.get("params")
        or "hardware" in root
    ):
        raise core.Unknown(
            "expected a single unbound mapping with one input and 2–32 outputs. For other intents, bind the physical maps, then use trace/solve and layout"
        )
    if any(doc.get("meta", {}).get(side, "fiber") != "fiber" for side in ("input", "outputs")):
        raise core.Unknown(
            "this synthesis rule models fiber input and fiber outputs. For other intents, bind the physical maps, then use trace/solve and layout"
        )
    for field in FIELDS + ["qRe", "qIm"]:
        if doc.get("units", {}).get(field, UNITS[field]) != UNITS[field]:
            raise ValueError(f"expected non-periodic {field} in {UNITS[field]}")
    src = doc["vectors"][root["in"][0]].get("v", {})
    if not {"lambda", "power"} <= src.keys() <= {"lambda", "power", "qRe", "qIm"} or any(
        type(x) not in (int, Q) for x in src.values()
    ):
        raise core.Unknown(
            "Fiber fan-out needs only numeric lambda, power and optional launch q. For other intents, bind the physical maps, then use trace/solve and layout"
        )
    core.keys(
        spec["requirements"],
        "board_mm spacing_mm independent_power",
        "direction steering input_efficiency coupling_efficiency sizes budget "
        "output_positions_mm gap_mm margin_mm radius_mm aperture ratio_scan",
    )
    wave = _positive(src["lambda"], "lambda")
    power = _positive(src["power"], "power")
    return doc, req, root, wave, power, sku_rank, fanout.launch(req, src, wave)


def _report(solution, trials, evaluated, launch_eta, eta, lower):
    chosen, compiled, report, bom, geometry, balance, names, screening = solution
    alignment = audit({"document": chosen.document})
    geometry["coupling"] = {
        "structure": alignment["structure"],
        "state": alignment["state"],
        "assignments": {
            f"F{i}": [k.split("__")[-1] for k in head["mirrors"]]
            for i, head in enumerate(alignment["heads"].values(), 1)
        },
    }
    scope = [
        "Rank includes setup controls. Only scheduled axes may move during a run.",
        "This fiber proposal does not assume a PM controller. Check polarization at every receiver.",
        "Ideal P-polarized CW launch with lossless waveplates, taps and mirrors.",
        "Coupling efficiency, mode overlap, steering range and locking noise need calibration.",
        "Apertures, mounted envelopes, thermal limits and mounting holes need physical review.",
        "Jacobian rank is local. Optical constraints were checked only at this working point.",
    ]
    angles = {
        key[4:]: float(report["operating_point"][target])
        for key, target in names.items()
        if key.startswith("axis") and target in report["operating_point"]
    }
    for key, value in (
        ("layout", geometry),
        ("compiled", compiled),
        ("analysis", report),
        ("coupling", alignment),
        ("parts", bom),
        ("trials", trials),
        ("power_balance", balance),
    ):
        chosen.record(key, value)
    if screening["model"] != "unspecified":
        chosen.record("aperture", screening)
    incident = balance["pre_coupler_mw"]
    outputs = list(incident)
    return dict(
        state="unknown",
        nominal="pass",
        placement=geometry["placement"]["state"],
        aperture=screening,
        scope=scope,
        rank=report["rank"],
        power_rank=report["rank"],
        coupling=chosen.view("coupling"),
        trials=trials,
        evaluated=evaluated,
        design=chosen.as_dict(),
        unresolved=[item["instance"] for item in bom if not item["sku"]],
        assumed_input_eta=plain(launch_eta),
        assumed_coupling_eta=plain(eta),
        output_mw={k: float(report["point"]["outputs"][k]["power"]) for k in outputs},
        outputs=geometry["outputs"],
        angles_deg=angles,
        power_balance=balance,
        min_required_eta={
            k: float(v) / incident[k] if incident[k] else None
            for k, v in zip(outputs, lower, strict=True)
        },
        manufacturing_released=False,
    )


def propose(spec):
    """Try passive fiber distributions, sharing one layout budget across families.

    Optional top-level sku_order ranks catalog SKUs from most preferred to
    least preferred after filtering. Unlisted eligible SKUs remain available.
    A successful nominal design retains overall unknown status until the assumed
    optical losses and mechanical dimensions have been checked independently.
    """
    doc, req, root, wave, power, sku_rank, profile = _intent(spec)
    outputs = root["out"]
    n = len(outputs)
    launch_eta, eta = _requirements(req, n)
    shots, moving = _sequence(req, outputs)
    available = _positive(power * launch_eta * eta, "available power")
    lower, upper = _bounds(doc, outputs)
    for i, hi in enumerate(upper):
        if hi is not None and lower[i] > hi:
            return dict(
                state="fail",
                reason="contradictory_power_bounds",
                port=outputs[i],
                lower_mw=plain(lower[i]),
                upper_mw=plain(hi),
                evaluated=0,
                manufacturing_released=False,
            )
    if sum(lower) > available:
        return dict(
            state="fail",
            reason="passive_power_bound",
            required_mw=plain(sum(lower)),
            available_mw=plain(available),
            evaluated=0,
            manufacturing_released=False,
        )

    caps = [available if hi is None else min(hi, available) for hi in upper]
    options = {
        key: req[key]
        for key in (
            "board_mm",
            "spacing_mm",
            "direction",
            "output_positions_mm",
            "gap_mm",
            "margin_mm",
            "radius_mm",
        )
        if key in req
    }
    options["sizes"] = req.get("sizes", {})
    if profile is None:
        options["sizes"] = fanout.provisional_sizes(DEFAULT_SIZES, options["sizes"])
    screening = dict(
        state="unknown",
        model="unspecified",
        reason="Missing launch q or conservative beam radius. Apertures are unverified.",
        manufacturing_released=False,
    )
    budget = req.get("budget", 4096)
    # A smaller bill of materials is not evidence of alignment authority.
    # Explicit false is retained only for nominal, power-only studies.
    steering = [req.get("steering", True)]
    gates_needed = req["independent_power"] or (not shots and any(hi is not None for hi in upper))
    trials, solutions = [], []
    evaluated = 0
    for gates in [False, True] if gates_needed else [False]:
        if shots:
            weights = [w * available for w in shots[0][0]]
            allocation = weights, weights
        else:
            allocation = _allocate(lower, caps, available, gates)
        if allocation is None or (req["independent_power"] and not gates):
            # n-1 lossless taps alone cannot provide n independent outputs.
            issue = (
                "upper bounds require a dump path"
                if allocation is None
                else "insufficient independent power controls"
            )
            trials.append(
                dict(
                    local_power_controls=gates,
                    steering=None,
                    state="fail",
                    issues=[issue],
                    evaluated=0,
                )
            )
            continue
        for steer in steering:
            row = dict(local_power_controls=gates, steering=steer, evaluated=0)
            trials.append(row)
            if evaluated >= budget:
                row.update(state="unknown", issues=["layout budget exhausted"])
                break
            inventory = None
            mounted = (
                fanout.standard(
                    n, req, wave, power * launch_eta, profile, sku_rank, gates=gates, moving=moving
                )
                if steer
                else None
            )
            if mounted and mounted[0]["state"] != "pass":
                row["kit_issues"] = mounted[0]["issues"]
                row["evaluated"] = mounted[0]["evaluated"]
                evaluated += row["evaluated"]
                if evaluated >= budget:
                    row.update(state="unknown", issues=row["kit_issues"])
                    continue
                mounted = None
            if mounted:
                geometry, inventory, evidence = mounted
                if evidence:
                    screening = evidence
            elif profile is None:
                geometry = fanout_layout(
                    n,
                    steering=steer,
                    independent=gates,
                    budget=budget - evaluated,
                    planning_pitch=12.5,
                    **options,
                )
            else:
                geometry, inventory, screening = fanout.place(
                    n,
                    gates,
                    steer,
                    profile,
                    power * launch_eta,
                    sku_rank,
                    DEFAULT_SIZES,
                    options,
                    budget - evaluated,
                )
                if geometry["state"] != "pass" and sku_rank and screening["passes"] > 0:
                    spent = geometry["evaluated"]
                    if spent < budget - evaluated:
                        row["preferred_layout_issues"] = geometry["issues"]
                        geometry, inventory, screening = fanout.place(
                            n,
                            gates,
                            steer,
                            profile,
                            power * launch_eta,
                            sku_rank,
                            DEFAULT_SIZES,
                            options,
                            budget - evaluated - spent,
                            compact=True,
                        )
                        geometry["evaluated"] += spent
                row["aperture"] = (
                    {k: v for k, v in screening.items() if k != "stations"}
                    if geometry["state"] == "pass"
                    else screening
                )
            row["evaluated"] += geometry["evaluated"]
            evaluated += geometry["evaluated"]
            if geometry["state"] != "pass":
                row.update(state=geometry["state"], issues=geometry["issues"])
                continue
            if not mounted:
                geometry["placement"] = dict(
                    state="unknown",
                    reason="Envelope study only. Bind HKsop kits and check actual holes with layout.",
                )
            candidate, bom = _tree(
                wave,
                power,
                allocation,
                geometry,
                gates,
                steer,
                eta,
                launch_eta,
                sku_rank,
                profile,
                inventory,
                shots[0][1] if shots else _ratios(allocation[0]),
            )
            for key in ("source", "note"):
                if key in root:
                    candidate["maps"]["System"][key] = root[key]
            chosen = Design(doc, req)
            chosen.replace(doc["root"], candidate)
            names = chosen.history[-1]["names"]
            compiled = compile_case(chosen.document, ["bench@1"])
            try:
                report = diagnose(compiled, [k + ".power" for k in outputs])
                balance = _balance(compiled, report, names, outputs, gates, power, lower)
                if shots:
                    schedule = _replay(compiled, names, outputs, shots, moving, available)
                    if schedule["nominal"] == "fail":
                        row.update(
                            state="fail",
                            issues=[f"shot {schedule['shot']} violates a constraint"],
                            counterexample=schedule,
                        )
                        continue
                    chosen.record("ratio_scan", schedule)
            except (ArithmeticError, core.Unknown) as exc:
                row.update(state="unknown", issues=["undefined working point: " + str(exc)])
                continue
            errors = [
                f"constraint {i}"
                for i, rule in enumerate(report["point"]["comparisons"])
                if not rule["satisfied"]
            ]
            if steer:
                check = audit({"document": chosen.document})
                if check["structure"] != "pass":
                    errors.append("insufficient independent receiver alignment")
            if req["independent_power"] and not _independent(doc, report, names, gates):
                errors.append("insufficient independent power controls")
            residual = abs(balance["residual_mw"])
            if not isfinite(residual) or residual > 1e-12 * balance["launched_mw"]:
                errors.append("power balance residual too large")
            row.update(
                state="fail" if errors else "pass",
                issues=errors,
                rank=report["rank"],
                items=len(bom),
            )
            if not errors:
                solutions.append(
                    (chosen, compiled, report, bom, geometry, balance, names, screening)
                )
    if not solutions:
        return dict(
            state="unknown",
            reason="candidate family exhausted",
            aperture=screening,
            trials=trials,
            evaluated=evaluated,
            manufacturing_released=False,
        )
    solution = min(solutions, key=lambda item: len(item[3]))
    result = _report(solution, trials, evaluated, launch_eta, eta, lower)
    if shots:
        result["ratio_scan"] = plain(core.loads(core.dumps(solution[0].view("ratio_scan"))))
    return result
