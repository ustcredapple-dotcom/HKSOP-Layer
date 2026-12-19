"""Turn verified catalogue bindings into world-space kit shapes, once per station."""

from hashlib import file_digest
from math import dist

from hksop.language import core
from hksop.library.records import filename
from hksop.realization.scene import require


def asset_path(root, ref):
    folder = root / "assets"
    path = folder / filename(ref)
    require(
        not root.is_symlink()
        and not folder.is_symlink()
        and not path.is_symlink()
        and path.is_file()
        and path.stat().st_size == ref["bytes"],
        "Missing or invalid STEP asset: " + path.name,
    )
    with path.open("rb") as f:
        require(
            file_digest(f, "sha256").hexdigest() == ref["sha256"],
            "STEP digest mismatch: " + path.name,
        )
    return path


def _split(shape, row, cad):
    spec = row["optical"]
    if not spec:
        return {"body": shape}
    pieces = cad.members(shape)
    ids = set(spec["members"])
    core.check(
        max(ids) < len(pieces) and len(ids) < len(pieces),
        "Invalid optical/housing split at " + row["id"],
    )
    for i in ids:
        box = _bounds(cad.triangles(pieces[i]))
        require(
            all(a - 0.02 <= v <= b + 0.02 for a, v, b in zip(box, row["center_mm"], box[3:])),
            "Optical member misses nominal point at " + row["id"],
        )
    return {
        "body": cad.compound([p for i, p in enumerate(pieces) if i not in ids]),
        "glass": cad.compound([p for i, p in enumerate(pieces) if i in ids]),
    }


def _bounds(triangles):
    points = [p for t in triangles for p in t]
    core.check(points, "Empty display mesh")
    return [fn(p[i] for p in points) for fn in (min, max) for i in range(3)]


def load(scene, root, cad):
    """Use the same placement matrices for projection, STEP and interference checks."""
    parts, shapes = [], {}
    board = scene["board"]
    width, height, _ = board["size_mm"]
    for row in scene["stations"]:
        name = row["id"]
        path = asset_path(root, row["asset"])
        if row.get("kit_map"):
            # Retain every face of a hash-verified assembly for its orthographic
            # projection. Splitting into solids would discard an open housing.
            shape, closed = cad.load_projection(path, row["matrix"])
            if not closed:
                require(row["optical"] is None, "Open housing cannot be split into optical solids")
                row["projection_only"] = True
        else:
            shape = cad.load_step(path, row["matrix"])
        holes = cad.mounting_holes(shape)
        for pt in row["holes_mm"]:
            require(
                any(
                    dist(pt, xy[:2]) < 0.01 and 2 * xy[2] >= board["hole_diameter_mm"] - 0.01
                    for xy in holes
                ),
                f"STEP mounting datum not confirmed at {name} {pt}",
            )
        row["verified_mounts"] = len(row["holes_mm"])
        for role, piece in _split(shape, row, cad).items():
            key = name + "." + role
            if not row.get("projection_only"):
                shapes[key] = piece
            mesh = cad.triangles(piece)
            x0, y0, z0, x1, y1, z1 = _bounds(mesh)
            core.check(
                x0 >= -0.001 and y0 >= -0.001 and x1 <= width + 0.001 and y1 <= height + 0.001,
                "Part outside board: " + key,
            )
            if role == "body":
                require(abs(z0) < 0.01, "Unverified seating plane at " + key)
            parts.append(
                dict(
                    id=key,
                    station=name,
                    title=row["name"],
                    label=row["model"] + " · " + role,
                    color="#24b8ae" if role == "glass" else "#728799",
                    anchor_mm=row["anchor_mm"],
                    triangles=mesh,
                )
            )
    for beam in scene["beams"]:
        # Only explicitly registered optical leaves on this particular leg are
        # exempt. Supports and housings stay in the solid obstruction query.
        beam["exclude"] = [k + ".glass" for k in beam["stations"] if k + ".glass" in shapes]
    return parts, shapes
