"""Transparent isometric thumbnail, using the plan's depth-tested triangle renderer."""

from math import ceil, cos, dist, hypot, isfinite, pi, sin, sqrt

from hksop.drawing.plan import raster

_RIGHT = 1 / sqrt(2)
_UP = 1 / sqrt(6)
_DEPTH = 1 / sqrt(3)
_LONG_SIDE = 1280


def _project(point):
    # Same orthonormal camera frame as the viewer's initial axonometric view.
    x, y, z = map(float, point)
    return (x + y) * _RIGHT, (y - x + 2 * z) * _UP, (x - y + z) * _DEPTH


def _surfaces(board, parts):
    """Darken inner bore walls. Never cover an actual opening with a drawn disc."""
    width, height, _ = map(float, board["size_mm"])
    for p in parts:
        if p["id"] != "BOARD":
            yield {
                "color": p["color"],
                "triangles": (tuple(map(_project, f)) for f in p["triangles"]),
            }
            continue
        skin, bores = [], []
        for face in p["triangles"]:
            (x, y, z), b, c = face
            wall = (b[2] != z or c[2] != z) and 0 < x < width and 0 < y < height
            (bores if wall else skin).append(face)
        for color, faces in ((p["color"], skin), ("#526f83", bores)):
            yield {"color": color, "triangles": (tuple(map(_project, f)) for f in faces)}


def _tubes(segments, mm_per_px):
    """Build closed tubes in camera space so the mesh can occlude each ray."""
    for a, b, radius in segments:
        length = dist(a, b)
        if not length:
            continue
        x, y, z = ((end - start) / length for start, end in zip(a, b))
        length_xy = hypot(x, y)
        u, v = (-y / length_xy, x / length_xy) if length_xy else (1, 0)
        # Maintain a two-pixel centerline for a subpixel beam in this preview.
        r = max(radius, mm_per_px)
        ring = []
        for i in range(12):
            c, s = r * cos(i * pi / 6), r * sin(i * pi / 6)
            offset = (u * c - z * v * s, v * c + z * u * s, (x * v - y * u) * s)
            ring.append(tuple(tuple(t + d for t, d in zip(p, offset)) for p in (a, b)))
        for i, (p, q) in enumerate(ring):
            prev, back = ring[i - 1]
            yield prev, p, back
            yield p, back, q
            yield a, prev, p
            yield b, back, q


def render(board, parts, beams) -> bytes:
    """Fit the projected scene at uniform scale and stream meshes one triangle at a time."""
    x0 = y0 = float("inf")
    x1 = y1 = -x0

    def extend(point, r=0.0):
        nonlocal x0, y0, x1, y1
        x, y, z = point
        if not all(map(isfinite, (x, y, z, r))) or r < 0:
            raise ValueError("Invalid preview geometry")
        x0, y0 = min(x0, x - r), min(y0, y - r)
        x1, y1 = max(x1, x + r), max(y1, y + r)

    parts = list(parts)
    if not any(p["id"] == "BOARD" and p["triangles"] for p in parts):
        raise ValueError("Missing board mesh")
    for part in parts:
        for face in part["triangles"]:
            for vertex in face:
                extend(_project(vertex))
    rays = []
    for beam in beams:
        a, b = _project(beam["start_mm"]), _project(beam["end_mm"])
        radius = float(beam["radius_mm"])
        extend(a, radius)
        extend(b, radius)
        rays.append((a, b, radius))
    scale = max(x1 - x0, y1 - y0) / (_LONG_SIDE - 64)
    if scale <= 0:
        raise ValueError("Degenerate scene")
    w, h = (ceil(length / scale) + 64 for length in (x1 - x0, y1 - y0))
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    sx, sy = w * scale / 2, h * scale / 2
    layers = list(_surfaces(board, parts))
    layers.append({"color": "#ff5e1f", "triangles": _tubes(rays, scale)})
    return raster(layers, (cx - sx, cy - sy, cx + sx, cy + sy), w, h)
