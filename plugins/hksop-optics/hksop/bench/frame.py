"""Import an immutable STEP fixture and extract *observed* horizontal support datums."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path

from hksop.language import core


def digest(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


@dataclass
class Fixture:
    description: dict
    shapes: dict


def pitch(holes, axis):
    lines = defaultdict(list)
    for xy in holes:
        lines[xy[1 - axis]].append(xy[axis])
    distances = Counter()
    for values in lines.values():
        values.sort()
        distances.update(round(y - x, 5) for x, y in zip(values, values[1:]) if y - x > 1e-3)
    if distances:
        candidate, votes = distances.most_common(1)[0]
        if votes >= 2:
            return candidate
    return None


def supports(cad, body, box):
    w, h, t = (v - u for u, v in zip(box[:3], box[3:], strict=True))
    if t <= 0 or min(w, h) < max(4 * t, 80):
        return []
    # A proper 180° rotation puts the top at the bore checker's local bottom.
    down = cad.transform(body, [[-1, 0, 0, 0], [0, 1, 0, 0], [0, 0, -1, box[5]], [0, 0, 0, 1]])
    holes = defaultdict(set)
    for x, y, r in cad.mounting_holes(down):
        holes[r].add((-x, y))
    groups = []
    for r, xy in sorted(holes.items()):
        if len(xy) < 4:
            continue
        dx, dy = pitch(xy, 0), pitch(xy, 1)
        if dx and dy and min(dx, dy) > 2 * r:
            groups.append(dict(diameter_mm=2 * r, step_mm=[dx, dy], xy_mm=sorted(xy)))
    return groups


def inspect(path):
    from hksop.cad import solids as cad

    path = Path(path)
    signature = digest(path)
    rows = {}
    shapes = {}
    with cad.kernel():
        for i, (labels, body) in enumerate(cad.occurrences(path)):
            ref = f"Frame/{i:05d}"
            box = cad._bounds(body)
            grid = supports(cad, body, box)
            transform = body.Location().Transformation()
            rows[ref] = dict(
                path=labels,
                bounds_mm=box,
                solids=len(cad.members(body)),
                grids=grid,
                matrix=[[transform.Value(r, c) for c in range(1, 5)] for r in range(1, 4)],
            )
            shapes[ref] = body
    core.check(rows and signature == digest(path), "Missing or changed STEP frame")
    planes = [k for k, row in rows.items() if row["grids"]]
    core.check(planes, "No horizontal plate with a measurable hole array")
    return Fixture(
        dict(
            step_sha256=signature,
            occurrences=rows,
            plates=planes,
            scope="Detected bore patterns only. Thread, fastening, flatness and load capacity are unknown.",
        ),
        shapes,
    )


def clearance_filter(fixture, budget=96):
    """Resolve a limited number of ambiguous AABB hits on large, hollow structures."""
    from functools import lru_cache

    from hksop.cad import solids as cad

    rows = fixture.description["occurrences"]
    remaining = budget

    @lru_cache(None)
    def clear(ref, box):
        nonlocal remaining
        size = rows[ref]["bounds_mm"]
        if remaining <= 0 or ref in fixture.description["plates"] or size[5] - size[2] < 120:
            return False
        remaining -= 1
        return cad.box_separated(fixture.shapes[ref], box, 0.1)

    return clear
