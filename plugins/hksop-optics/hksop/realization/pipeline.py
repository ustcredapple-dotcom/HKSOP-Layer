"""Ordered, fail-closed optical design review. Each run starts in an empty directory."""

from copy import deepcopy
from hashlib import file_digest
from pathlib import Path

from hksop.drawing import logic
from hksop.drawing import report as review
from hksop.engine.pipeline import compile_case
from hksop.engine.point import evaluate
from hksop.language import core
from hksop.realization import binding, geometry, scene
from hksop.storage import library

STAGES = ("logic", "plan", "assembly")


def _save(folder, name, data):
    if not isinstance(data, str):
        data = core.dumps(data)
    (folder / name).write_text(data, encoding="utf-8")


def _logic(folder, req):
    doc = req["document"]
    _save(folder, "01-logic.svg", logic.render(doc))
    compiled = compile_case(
        doc, req.get("models", ["bench@1"]), req.get("catalogs", []), req.get("standards", [])
    )
    trace = evaluate(compiled)
    _save(folder, "01-trace.json", trace)
    core.check(
        all(r["satisfied"] for r in trace["comparisons"]),
        "Working point violates a graph constraint. Inspect 01-trace.json.",
    )
    return {"outputs": list(trace["outputs"]), "scope": "working_point_only"}, trace, compiled


def _physical_document(source, compiled):
    """Resolve bound kit poses from the same parameter set used for the trace."""
    doc = deepcopy(source)
    stations = {}
    bindings = compiled.get("meta", {}).get("resolution", {}).get("bindings", {})
    for key, node in doc["maps"].items():
        if node["op"] != "bench_kit":
            continue
        node["params"] = bindings[key]["params"]
        hardware = compiled["maps"][key].get("hardware", key)
        station = node.get("hardware", hardware.rsplit("/", 1)[-1])
        core.check(
            stations.setdefault(station, hardware) == hardware,
            "Different kits share station " + station,
        )
        node["hardware"] = station
    doc["factors"] = compiled.get("factors", {})
    return doc


def _plan(folder, req, trace, compiled):
    from hksop.drawing import plan

    for port, values in trace["vectors"].items():
        scene.require(
            not any(values.get(k, 0) for k in ("dx", "da", "dh", "db")),
            "Off-axis ray deviations need an explicit physical pose at " + port,
        )
    root = library.attached()
    scene.require(
        "placement" in req, "Missing physical placement. Supply board, ports and kit bindings."
    )
    scene.require(root is not None, "Attach a verified HKSOP-Library or set HKSOP_LIBRARY")
    revision, index, _ = library.read(root)
    doc = _physical_document(req["document"], compiled)
    model = scene.resolve(doc, req["placement"], index)
    model["library_revision"] = revision
    binding.check(model, doc, trace, index)
    from hksop.cad import solids

    with solids.kernel():
        parts, shapes = geometry.load(model, root, solids)
    _save(folder, "02-scene.json", model)
    _save(folder, "02-board.svg", plan.render(model["board"], parts, model["beams"]))
    return model, parts, shapes


def _assembly(folder, model, parts, shapes):
    from hksop.cad import solids

    surface_kits = [r["id"] for r in model["stations"] if r.get("projection_only")]
    scene.require(
        not surface_kits, "Open STEP surfaces support projection only at " + ", ".join(surface_kits)
    )
    board = model["board"]
    with solids.kernel():
        plate = solids.board(board)
        shapes = {"BOARD": plate, **shapes}
        path = folder / "03-assembly.step"
        solids.export(shapes, path)
        report = solids.verify(shapes, path, model["beams"])
        plate_mesh = solids.triangles(plate)
    unregistered = [r["id"] for r in model["stations"] if not r["optical"]]
    if unregistered:
        report["issues"].append("Unregistered optical material at " + ", ".join(unregistered))
        if report["state"] == "pass":
            report["state"] = "unknown"
    report.update(
        catalog_checks={r["id"]: r["catalog_checks"] for r in model["stations"]},
        optical_registration={r["id"]: r["optical"] for r in model["stations"]},
        residuals=model["residuals"],
        library_revision=model["library_revision"],
        scope="Static assembly, registered leaf exemptions and supplied beam radius. No dynamic, optical coating or machining qualification.",
        optical_exemptions={b["id"]: b["exclude"] for b in model["beams"]},
        verified_mounts={r["id"]: r["verified_mounts"] for r in model["stations"]},
    )
    _save(folder, "03-verification.json", report)
    from hksop.drawing import preview, viewer

    plate_part = dict(
        id="BOARD",
        station="BOARD",
        title="Breadboard",
        label="Breadboard",
        triangles=plate_mesh,
        color="#cbd6dc",
    )
    scene_parts = [plate_part, *parts]
    _save(folder, "03-viewer.html", viewer.render(board, scene_parts, model["beams"], report))
    (folder / "03-preview.png").write_bytes(preview.render(board, scene_parts, model["beams"]))
    return dict(
        state=report["state"],
        counts=report["counts"],
        issues=report["issues"],
        collisions=len(report["collisions"]),
        internal_collisions=len(report["internal_collisions"]),
        obstructions=len(report["obstructions"]),
    )


def build(request, folder):
    """Run a prefix of the workflow, retaining completed evidence on a later failure."""
    folder = Path(folder)
    req = core.loads(core.dumps(request))
    core.keys(req, "document", "models catalogs standards placement through")
    through = req.get("through", "assembly")
    core.check(through in STAGES, "through must be logic, plan or assembly")
    folder.mkdir(parents=True, exist_ok=False)
    _save(folder, "request.json", req)
    stages = []
    for stage in STAGES:
        row = {"stage": stage, "state": "pass"}
        stages.append(row)
        try:
            if stage == "logic":
                evidence, trace, compiled = _logic(folder, req)
                row.update(evidence)
            elif stage == "plan":
                model, parts, shapes = _plan(folder, req, trace, compiled)
                surface_kits = [r["id"] for r in model["stations"] if r.get("projection_only")]
                if surface_kits:
                    row["projection_only"] = surface_kits
                row.update(
                    library_revision=model["library_revision"],
                    stations=len(model["stations"]),
                    residuals=model["residuals"],
                )
            else:
                row.update(_assembly(folder, model, parts, shapes))
        except ImportError as exc:
            reason = (
                "Install the CAD extra (hksop-optics[cad])."
                if (exc.name or "").startswith("OCP")
                else "Required module unavailable"
            )
            row.update(state="unknown", reason=reason)
        except core.Unknown as exc:
            row.update(state="unknown", reason=str(exc))
        except (
            ValueError,
            TypeError,
            IndexError,
            KeyError,
            ArithmeticError,
            AttributeError,
        ) as exc:
            row.update(state="fail", reason=str(exc))
        except (RuntimeError, OSError) as exc:
            row.update(state="unknown", reason=f"{stage} unavailable ({type(exc).__name__})")
        if row["state"] != "pass" or stage == through:
            break

    def info(path):
        with path.open("rb") as f:
            return dict(sha256=file_digest(f, "sha256").hexdigest(), bytes=path.stat().st_size)

    files = {f.name: info(f) for f in sorted(folder.iterdir()) if f.is_file()}
    design_id = req["document"].get("id") if isinstance(req["document"], dict) else None
    report = dict(
        format="HKSOP-Realization/1",
        state=row["state"],
        through=through,
        design_id=design_id if isinstance(design_id, str) else "HKSOP",
        stages=stages,
        files=files,
        manufacturing_released=False,
    )
    _save(folder, "index.html", review.render(report))
    files["index.html"] = info(folder / "index.html")
    _save(folder, "manifest.json", report)
    return report
