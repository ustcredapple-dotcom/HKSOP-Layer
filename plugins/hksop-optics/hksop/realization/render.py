"""Export the reconciled world inventory using original STEP occurrences only."""

import math
import re
import stat
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from hksop.drawing import viewer
from hksop.language import core
from hksop.library import handoff, mounts, review
from hksop.realization import geometry
from hksop.storage import library


def _hash(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _shapes(cad, result, temp):
    shapes, info, missing, cache = {}, {}, {}, {}
    for k, b in result["boards"].items():
        tag = "Board/" + k
        if (sig := mounts.fingerprint(b["grid"])) not in cache:
            cache[sig] = cad.board(b["grid"])
        shapes[tag] = cad.transform(cache[sig], b["matrix"])
        info[tag] = dict(station=k, state="board", color="#a9b9c4", label="Board")
    root = library.attached()
    for k, row in result["components"].items():
        tag = "Station/" + k
        status = row["state"]
        if status == "review_blocked":
            mapping, step = handoff.names(result["wishes"][k])
            path = temp / step
            path.write_bytes(result.artifacts[step])
            doc = review.validate(core.loads(result.artifacts[mapping].decode("utf-8")))
            core.check(
                doc["wish_sha256"] == mounts.fingerprint(result["wishes"][k])
                and doc["step"] == review.step_info(path),
                "Unbound Creator geometry",
            )
            parts = cad.assembly_parts(path)
            core.check(
                len(parts) == result["handoff"]["jobs"][k]["solid_count"],
                "Changed review part count",
            )
            shape = cad.compound(list(parts.values()))
            label = "Held · " + " + ".join(row["controls"])
            color, digest = "#ed894b", doc["step"]["sha256"]
        elif "asset" in row:
            core.check(root is not None, "Missing original Library")
            digest = row["asset"]["sha256"]
            if digest not in cache:
                path = geometry.asset_path(root, row["asset"])
                cache[digest] = cad.load_projection(
                    path, [[int(i == j) for j in range(4)] for i in range(4)]
                )[0]
            shape = cache[digest]
            label = row["record"]
            color = "#d4af65" if status == "stock_under_review" else "#577e96"
        else:
            missing[k] = result["handoff"]["jobs"][k].get("reason", status)
            continue
        shapes[tag] = cad.transform(shape, row["matrix"])
        info[tag] = dict(station=k, state=status, color=color, label=label, original_sha256=digest)
    return shapes, info, missing


def _measured(cad, shape, row, name):
    """Verify the actual world-space face and four foot bores in the assembly."""
    faces = [
        (point, n)
        for point, n in cad.disk_faces(shape, 12.7)
        if math.dist(n, row["normal"]) < 1e-8 and math.dist(point, row["center_mm"]) < 1e-5
    ]
    core.check(len(faces) == 1, "Optical face missing or displaced at " + name)
    point, n = faces[0]
    matrix = row["matrix"]
    holes = cad.mounting_holes(shape, base=float(matrix[2][3]))
    found = []
    for x in (-12.5, 12.5):
        for y in (-12.5, 12.5):
            pos = [float(r[0]) * x + float(r[1]) * y + float(r[3]) for r in matrix[:2]]
            hits = [p for p in holes if abs(p[2] - 3.2) < 1e-5 and math.dist(p[:2], pos) < 1e-5]
            core.check(len(hits) == 1, "Incorrect world mounting pattern at " + name)
            found.append(list(hits[0][:2]))
    return dict(
        front_mm=point,
        normal=n,
        mounting_holes_mm=found,
        model_error_mm=math.dist(point, row["center_mm"]),
        target_error_mm=math.dist(point, row["target_mm"]),
        normal_error=math.dist(n, row["normal"]),
    )


def _readback(cad, path, shapes, info, result):
    """Match world-space occurrences, including any projection-only kit surfaces."""
    actual = cad._readback(path)
    core.check(actual.keys() == shapes.keys(), "Changed assembly station list")
    for tag, shape in actual.items():
        source = shapes[tag]
        bounds = cad._bounds(shape)
        count = len(cad.members(shape))
        core.check(
            math.dist(bounds, cad._bounds(source)) < 0.001 and count == len(cad.members(source)),
            "Changed pose or body count: " + tag,
        )
        info[tag].update(solids=count, bounds_mm=bounds, closed=cad._closed(shape))
    for tag, item in info.items():
        if item["state"] == "review_blocked":
            row = result["components"][item["station"]]
            item["measurements"] = _measured(cad, actual[tag], row, item["station"])
    return actual


def build(request, result, output, *, observe=None):
    """Write a new linked STEP, viewer and station list. This never grants release."""
    core.check(
        result.get("source_sha256") == mounts.fingerprint(request),
        "Assembly no longer matches the request",
    )
    from hksop.cad import solids as cad

    output = Path(output)
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    output.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=output.parent) as tmp, cad.kernel():
        folder = Path(tmp) / "model"
        folder.mkdir()
        shapes, info, missing = _shapes(cad, result, Path(tmp))
        core.check(shapes, "No bound geometry. Inspect the Creator receipt")
        path = folder / "assembly.step"
        cad.export(shapes, path)
        register, page = _inspect(cad, path, shapes, info, missing, result, observe=observe)
        (folder / "view.html").write_bytes(page)
        (folder / "registration.json").write_text(core.dumps(register) + "\n", encoding="utf-8")
        if output.exists() or output.is_symlink():
            raise FileExistsError(output)
        folder.rename(output)
    return dict(
        state="unknown",
        step_sha256=register["files"]["assembly.step"],
        instances=len(info),
        missing=sorted(missing),
        beams=register["beams"],
        manufacturing_released=False,
    )


def _inspect(cad, path, shapes, info, missing, result, *, observe=None):
    actual = _readback(cad, path, shapes, info, result)
    if observe is not None:
        observe(actual, {k: v["bounds_mm"] for k, v in info.items()})

    def display(k, v):
        singular = []
        mesh = cad.triangles(v, singular=singular)
        if singular:
            info[k]["unmeshed_zero_area"] = singular
            info[k]["label"] += f" · {len(singular)} unmeshed zero-area face(s)"
        return dict(id=k, title=info[k]["state"], triangles=mesh, **info[k])

    parts = (display(k, v) for k, v in actual.items())
    beams = [b for b in result["beams"] if b["resolved"]]
    board = dict(size_mm=[1, 1, 1], pitch_mm=1, origin_mm=[0, 0], hole_diameter_mm=0)
    page = viewer.render(board, parts, beams, dict(state="unknown", world=True, missing=missing))
    page = page.encode("utf-8")
    register = dict(
        format="HKSOP-AssemblyRender/1",
        state="unknown",
        project_sha256=result["source_sha256"],
        inventory_sha256=mounts.fingerprint(result),
        files={"assembly.step": _hash(path), "view.html": sha256(page).hexdigest()},
        instances=info,
        missing=missing,
        beams=len(beams),
        omitted_beams=result["checks"]["incomplete_beams"],
        manufacturing_released=False,
        placement_allowed=False,
        scope="STEP occurrence, bounds and count readback. No collision or support qualification.",
    )
    return register, page


def _data(path):
    """Ignore the STEP clock and OCCT's process-wide occurrence counter only."""
    fingerprint = sha256()
    base = None
    with path.open("rb") as stream:
        for i, line in enumerate(stream):
            if i == 3:
                line, n = re.subn(
                    rb"^FILE_NAME\('Open CASCADE Shape Model','[0-9]{4}(-[0-9]{2}){2}T[0-9]{2}(:[0-9]{2}){2}'",
                    b"FILE_NAME('Open CASCADE Shape Model',''",
                    line,
                )
                core.check(n == 1, "Unexpected STEP header")
            elif b" = NEXT_ASSEMBLY_USAGE_OCCURRENCE(" in line:
                # OCCT wraps these lines according to the counter's width. The
                # encoded station, occurrence order and both links are significant.
                while not line.rstrip().endswith(b";"):
                    part = stream.readline()
                    core.check(part and len(line) < 65536, "Broken assembly link")
                    line = line.rstrip() + part.lstrip()
                match = re.match(rb"^#\d+ = NEXT_ASSEMBLY_USAGE_OCCURRENCE\('(\d+)'", line)
                core.check(match, "Missing occurrence number")
                number = int(match[1])
                if base is None:
                    base = number
                line = line[: match.start(1)] + str(number - base).encode() + line[match.end(1) :]
            fingerprint.update(line)
    return fingerprint.digest()


def verify(request, result, output, *, observe=None):
    """Re-export original occurrences, measure the supplied STEP and regenerate its viewer."""
    from hksop.cad import solids as cad

    folder = Path(output)
    files = {"registration.json", "assembly.step", "view.html"}
    core.check(
        not folder.is_symlink() and folder.is_dir() and {p.name for p in folder.iterdir()} == files,
        "Unexpected model directory",
    )
    for name in files:
        meta = (folder / name).lstat()
        core.check(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1, "Unsafe model file")
    core.check(result["source_sha256"] == mounts.fingerprint(request), "Unbound assembly request")
    with TemporaryDirectory() as tmp, cad.kernel():
        shapes, info, missing = _shapes(cad, result, Path(tmp))
        fresh = Path(tmp) / "originals.step"
        cad.export(shapes, fresh)
        path = folder / "assembly.step"
        core.check(_data(fresh) == _data(path), "Assembly differs from re-exported originals")
        register, _ = _inspect(cad, path, shapes, info, missing, result, observe=observe)
        core.check(
            _hash(folder / "view.html") == register["files"]["view.html"],
            "Changed viewer or geometry",
        )
        core.check(
            (folder / "registration.json").read_bytes() == (core.dumps(register) + "\n").encode(),
            "Incorrect model registration",
        )
    return dict(
        instances=len(info),
        missing=sorted(missing),
        beams=register["beams"],
        step_sha256=register["files"]["assembly.step"],
        placement_allowed=False,
    )
