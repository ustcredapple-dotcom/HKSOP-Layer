"""Frame-aware review layered on the actual registered optical STEP viewer."""

import json
from pathlib import Path

from hksop.drawing import viewer
from hksop.language import core


def frame_display(fixture):
    from hksop.cad import solids as cad

    frames = []
    omitted = {}
    with cad.kernel():
        for key, body in fixture.shapes.items():
            row = fixture.description["occurrences"][key]
            dense = any(len(r["xy_mm"]) >= 100 for r in row["grids"])
            mesh, issues = cad.reference_mesh(body, dense)
            if any(issues.values()):
                omitted[key] = issues
            label = " / ".join(a or b for a, b in row["path"][-2:])
            frames.append(
                viewer._part(
                    dict(
                        id=key,
                        title="Frame",
                        station=key,
                        label=label,
                        color="#bfcad0" if row["grids"] else "#899fae",
                        triangles=mesh,
                    )
                )
            )
    return frames, omitted


def optics(folder):
    parts = Path(folder, "view.html").read_text(encoding="utf-8")
    prefix, suffix = viewer._HTML.split("SCENE_DATA")
    core.check(
        parts.startswith(prefix) and parts.endswith(suffix),
        "Not a matching assembly viewer",
    )
    return json.loads(parts[len(prefix) : -len(suffix)])


def safe_json(data):
    raw = json.dumps(
        data, allow_nan=False, separators=(",", ":"), ensure_ascii=True, sort_keys=True
    )
    return raw.replace("&", r"\u0026").replace("<", r"\u003c").replace(">", r"\u003e")


def plain(v):
    """All numerical display values are derived; exact originals remain in the bundle."""
    if isinstance(v, dict):
        return {k: plain(x) for k, x in v.items()}
    if isinstance(v, (tuple, list)):
        return [plain(x) for x in v]
    if v is None or isinstance(v, (str, int, float)):
        return v
    return float(v)


def describe(report, machine, inventory):
    from collections import defaultdict

    props = report["assembly"]["instances"]
    routes = report["realization"]["routes"]
    specs = report["coordinates"]
    groups = defaultdict(list)
    for port, route in routes.items():
        key = route["stations"][0].split("_")[0]
        groups[key].append(port)
    paths = []
    for beam in inventory["beams"]:
        if not beam["resolved"]:
            continue
        tag = beam["id"]
        row = report["profile"][tag]
        paths.append(
            dict(
                id=tag,
                port=row["port"],
                wavelength=row["wavelength_nm"],
                meter=tag.startswith("Monitor"),
                group=beam["from"].split("_")[0],
                ends=[beam["from"], beam["to"]],
            )
        )
    meta = {
        k: dict(
            kind=machine["stations"][k]["kind"],
            record=row.get("record"),
            center=row.get("center_mm") or row.get("target_mm"),
            state=row["state"],
            board=row.get("board") or machine["stations"][k].get("board"),
            reason=machine["stations"][k].get("reason")
            or report["handoff"]["jobs"].get(k, {}).get("reason"),
            controls=row.get("controls", []),
            settings=report["handoff"]["jobs"].get(k, {}).get("settings"),
        )
        for k, row in report["inventory"].items()
    }
    service = {
        k: dict(
            members=row["members"],
            path=row["clear_sweep"],
            sites=row["noncollinear_sites_mm"],
        )
        for k, row in report["service"].items()
        if row["proven"]
    }
    gaps = {
        k: [line for item in row["failed_faces"] for line in item["outlines"]]
        for k, row in report["frame_display"].items()
        if row["failed_faces"]
    }
    return plain(
        dict(
            groups=groups,
            labels={k: v["role"] for k, v in specs.items()},
            meta=meta,
            flight=paths,
            service=service,
            gaps=gaps,
            singular=[k for k, row in props.items() if row.get("unmeshed_zero_area")],
            hits=report["routing"]["unrelated_crossings"],
            summary=report["summary"],
        )
    )


def page(folder, frames, report, machine, inventory):
    from importlib.resources import files

    data = optics(folder)
    meta = describe(report, machine, inventory)
    core.check(len(data["beams"]) == len(meta["flight"]), "Inconsistent beam metadata")
    data["parts"].extend(frames)
    data.update(meta)
    return (
        files(__package__)
        .joinpath("view.html")
        .read_text(encoding="utf-8")
        .replace("SCENE_DATA", safe_json(data))
    )
