"""Select and place a packaged atomic module at fixed orientation.

A named matrix is a transfer requirement. Compare all affine coefficients,
including the constant column, before solving a particular working point.
"""

from copy import deepcopy

from hksop.design.layout import layout
from hksop.engine.analysis import solve_checked
from hksop.engine.pipeline import compile_case
from hksop.engine.point import evaluate
from hksop.engine.solver import lower
from hksop.language import core, matrix
from hksop.library import module, mounts


class Incompatible(Exception):
    """An explicit mismatch in a finite candidate list."""


def _require(test, message):
    if not test:
        raise Incompatible(message)


def _signature(doc):
    """Expose each incident component as an independent formal symbol."""
    graph = deepcopy(doc)
    root = graph["maps"][graph["root"]]
    units, _ = core.dimensions(graph["units"])
    fs = graph.setdefault("factors", {})
    for v in root["in"]:
        values = graph["vectors"][v]["v"]
        for k in values:
            # A dot never occurs inside a factor ID. Use a length-prefixed
            # internal name, with collision checks against physical controls.
            name = f"External{len(v)}_{v}_{k}"
            while name in fs or name in graph["maps"] or name in graph["vectors"]:
                name += "_"
            fs[name] = dict(role="control", unit=units[k], value=0, range=[-1, 1])
            values[k] = "@" + name
    graph["constraints"] = []
    data = lower(graph)
    return {
        ref: (
            data["fields"][ref]["unit"],
            {k: v for k, v in data["fields"][ref]["coeff"].items() if v},
        )
        for group in data["outputs"].values()
        for ref in group
    }


def _bind(target, require_matrix, candidate):
    doc = deepcopy(candidate["document"])
    root = doc["maps"][doc["root"]]
    goal = target["maps"][target["root"]]
    for key in ("in", "out"):
        _require(root[key] == goal[key], "Port names or order differ")
    for k, v in target.get("units", {}).items():
        _require(doc.get("units", {}).get(k) == v, "Unit mismatch at " + k)
    for v in goal["in"]:
        declared = target["vectors"][v]
        current = doc["vectors"][v]
        _require(
            declared.get("v", {}).keys() == current.get("v", {}).keys(),
            "Input fields differ at " + v,
        )
        for tag in ("frame", "anchor"):
            if tag in declared:
                _require(declared[tag] == current.get(tag), "Input datum mismatch at " + v)
        current["v"] = deepcopy(declared["v"])
    if require_matrix:
        fs = doc.get("factors", {})
        _require(target.get("factors", {}).keys() == fs.keys(), "Factor identity mismatch")
        for k, need in target.get("factors", {}).items():
            have = fs[k]
            _require(
                (need["unit"], need["role"]) == (have["unit"], have["role"]),
                "Factor type mismatch at " + k,
            )
            if need["role"] == "fixed":
                _require(need["value"] == have["value"], "Fixed parameter differs at " + k)
            elif need["role"] == "control" and need.get("range") and have.get("range"):
                lo, hi = need["range"]
                _require(
                    have["range"][0] <= lo <= hi <= have["range"][1],
                    "Control range unavailable at " + k,
                )
                fs[k] = dict(have, range=[lo, hi], value=need["value"])
            else:
                _require(need == have, "Factor domain differs at " + k)
    for v in goal["out"]:
        expected = target["vectors"][v]
        for tag in ("frame", "anchor"):
            if tag in expected:
                _require(
                    expected[tag] == doc["vectors"][v].get(tag), "Output datum mismatch at " + v
                )
        for key, val in expected.get("v", {}).items():
            doc.setdefault("constraints", []).append(
                dict(lhs=v + "." + key, cmp="==", rhs=val, use="target")
            )
    doc.setdefault("constraints", []).extend(deepcopy(target.get("constraints", [])))
    compiled = compile_case(doc, candidate["models"])
    if require_matrix:
        _require(_signature(compiled) == _signature(target), "Affine transfer mismatch")
    return compiled


def _xy(v):
    core.check(isinstance(v, list) and len(v) == 2, "Expected an XY coordinate pair")
    return list(map(core.number, v))


def _place(spec, doc):
    _require(
        not mounts.is_mount(doc["meta"]),
        "Use layout with the original mount wish for spatial presets",
    )
    geo = doc["meta"]["layout"]
    _require(geo["height_mm"] == spec["height_mm"], "Optical height mismatch")
    if "motorized" in spec:
        _require(spec["motorized"] == geo["motorized"], "Actuation mismatch")
    w, h = _xy(spec["board_mm"])
    pitch = core.number(spec.get("grid_mm", core.number(25) / 2))
    core.check(min(w, h, pitch) > 0, "Positive board size and grid required")
    holes = geo.get("holes_mm", [])
    if not holes:
        raise core.Unknown("No mounting holes for grid verification")
    anchors = []
    for name, requirement in spec["ports"].items():
        core.keys(requirement, "point_mm direction")
        _require(name in geo["ports"], "Unknown physical datum " + name)
        port = geo["ports"][name]
        _require(
            port["direction"] == _xy(requirement["direction"]), "Direction mismatch at " + name
        )
        anchors.append(
            [a - b for a, b in zip(_xy(requirement["point_mm"]), port["offset_mm"], strict=True)]
        )
    core.check(anchors, "At least one absolute optical datum is required")
    center = anchors[0]
    _require(all(t == center for t in anchors), "Named port datums require different placements")

    def world(q):
        return [center[0] + q[0], center[1] + q[1]]

    mounted = list(map(world, holes))
    _require(
        all(0 < x < w and 0 < y < h and x % pitch == 0 and y % pitch == 0 for x, y in mounted),
        "Mounting holes miss the board grid",
    )
    nodes = [dict(id=doc["id"], kind="module", size_mm=geo["size_mm"], center_mm=center)]
    for obstacle in spec.get("obstacles", []):
        core.keys(obstacle, "id size_mm center_mm")
        nodes.append(dict(obstacle, kind="keepout"))
    board = layout(
        dict(
            board_mm=[w, h],
            nodes=nodes,
            edges=[],
            gap_mm=spec.get("gap_mm", 1),
            margin_mm=spec.get("margin_mm", 0),
        )
    )
    _require(board["state"] == "pass", "Board check failed: " + " ".join(board["issues"]))
    datums = {
        k: dict(
            point_mm=world(v["offset_mm"]),
            direction=v["direction"],
            side="in" if k in doc["maps"][doc["root"]]["in"] else "out",
        )
        for k, v in geo["ports"].items()
    }
    board["module"] = dict(
        center_mm=center, height_mm=geo["height_mm"], grid_mm=pitch, holes_mm=mounted, ports=datums
    )
    return board


def select(request):
    """Try a fixed finite list. A geometric or transfer mismatch rejects one candidate."""
    core.keys(request, "document modules placement")
    candidates = request["modules"]
    core.check(isinstance(candidates, list) and candidates, "Supply at least one module")
    placement = request["placement"]
    core.keys(placement, "board_mm height_mm ports", "grid_mm motorized gap_mm margin_mm obstacles")
    core.check(
        isinstance(placement["ports"], dict) and core.number(placement["height_mm"]) > 0,
        "Expected named ports and a positive height",
    )
    if "motorized" in placement:
        core.check(
            type(placement["motorized"]) is int and placement["motorized"] in (0, 1),
            "Expected motorized=0 or 1",
        )
    require_matrix = request["document"]["format"] == matrix.FORMAT
    target = matrix.document(request["document"])
    if not require_matrix:
        root = target["maps"][target["root"]]
        core.check(
            root["op"] == "unknown"
            and len(target["maps"]) == 1
            and not target.get("factors")
            and not root.get("params")
            and not target.get("contract"),
            "Use a single unknown intent without private factors, or a named matrix",
        )
    trials = []
    summary = dict(
        trials=trials,
        manufacturing_released=False,
        scope="finite supplied modules, named local ports, nominal affine targets, planar envelope",
    )
    # A fixed alignment needs no programmed motion. Prefer passive packages
    # within this nominal search. Keep caller order inside each class.
    validated = map(module.validate, candidates)
    if "motorized" not in placement:
        validated = sorted(validated, key=lambda c: c["document"]["meta"]["layout"]["motorized"])
    for candidate in validated:
        source = candidate["document"]
        row = dict(
            id=source["id"],
            revision=source["meta"]["module"]["revision"],
            motorized=source["meta"]["layout"]["motorized"],
        )
        trials.append(row)
        try:
            board = _place(placement, source)
            compiled = _bind(target, require_matrix, candidate)
            solution = solve_checked(compiled)
            for check in ("nominal_domain", "targets"):
                if solution[check] == "unknown":
                    raise core.Unknown("Indeterminate " + check)
                _require(solution[check] != "fail", "Unreachable " + check)
            fs = compiled.get("factors", {})
            for k, value in (solution["witness"] or {}).items():
                fs[k]["value"] = value
            replay = evaluate(compiled)
            if not all(c["satisfied"] for c in replay["comparisons"]):
                raise core.Unknown("This setting does not meet every acceptance test")
            row["state"] = "pass"
            return dict(
                summary,
                state="pass",
                module=source["meta"]["module"],
                step=source["meta"]["step"],
                matrix_checked=require_matrix,
                layout=board,
                witness=solution["witness"],
                outputs=replay["outputs"],
                comparisons=replay["comparisons"],
                aperture_state=replay["aperture_state"],
                document=compiled,
            )
        except Incompatible as exc:
            row.update(state="fail", reason=str(exc))
        except core.Unknown as exc:
            row.update(state="unknown", reason=str(exc))
    return dict(
        summary, state="unknown" if any(t["state"] == "unknown" for t in trials) else "fail"
    )
