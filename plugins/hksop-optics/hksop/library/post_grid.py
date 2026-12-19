"""Search a square four-hole post grid in the optical carrier's frame."""

from itertools import product
from math import floor, isfinite
from numbers import Real

from hksop.language import core

_EPS = 1e-9  # mm, for round-off at exact grid and stroke boundaries only


def _num(x):
    core.check(
        isinstance(x, Real) and not isinstance(x, bool) and isfinite(x), "Expected a finite number"
    )
    return float(x)


def _axis(c):
    axis = c.get("translational_axis", "")
    core.check(isinstance(axis, str), "Invalid translational_axis")
    # Legacy constraints may explicitly prohibit both operations. Never relax a lock.
    suffix = " only, no reversal or reindexing"
    locked = axis.endswith(suffix)
    axis = axis.removesuffix(suffix).removesuffix(
        ", either sign by remounting on a free adjacent grid position"
    )
    core.check(axis in ("", "X", "Y", "+X", "-X", "+Y", "-Y"), "Unsupported translational_axis")
    for key in ("allow_reindex", "allow_reverse"):
        core.check(type(c.get(key, True)) is bool, f"Invalid {key}")
    return axis, locked


def _holes(anchor, pitch):
    return [[anchor[0] + x, anchor[1] + y] for x, y in product((-pitch, pitch), repeat=2)]


def poses(point, normal_az_deg, c, grid):
    """Two bracketing post positions suffice for a one-sided stroke <= one pitch.

    At zero yaw the mirror faces +Y and motion is along +X. Reversing turns
    the post, base and slide together while preserving the carrier orientation.
    """
    pitch = _num(c["pitch_mm"])
    edge = _num(c["edge_to_first_hole_mm"])
    margin = _num(c.get("min_body_edge_mm", 0))
    width = _num(c.get("post_width_mm", 35))
    core.check(pitch > 0 and min(edge, margin) >= 0 and width > 0, "Invalid post grid")
    core.check(_num(c.get("center_tol_mm", 0)) >= 0, "Invalid center tolerance")
    board = list(map(_num, c["board_mm"][:2]))
    occupied = c.get("occupied_holes_mm", [])
    core.check(
        isinstance(occupied, list) and all(isinstance(h, list) and len(h) == 2 for h in occupied),
        "Invalid occupied_holes_mm",
    )
    busy = [list(map(_num, h)) for h in occupied]
    yaws = c.get("allowed_base_yaw_deg", [0, 90, 180, 270])
    core.check(isinstance(yaws, list), "Invalid allowed_base_yaw_deg")
    allowed = {_num(yaw) % 360 for yaw in yaws}
    axis, locked = _axis(c)
    carrier = int((normal_az_deg - 90) % 360)
    i = (carrier // 90) % 2
    sign = 1 if carrier < 180 else -1
    along = sign * (point[i] - edge)
    cell = floor(along / pitch)
    if abs(along - (cell + 1) * pitch) <= _EPS:
        cell += 1
    phase = round(along - cell * pitch, 10)
    if abs(phase) <= _EPS:
        phase = 0.0
    j = 1 - i
    row = edge + round((point[j] - edge) / pitch) * pitch
    errors = []
    if abs(point[j] - row) > _EPS:
        errors.append("Transverse offset cannot be corrected by one slide")
    if width <= 2 * pitch:
        errors.append("Four-hole pattern does not fit post")
    if abs(pitch - float(grid["pitch_mm"])) > _EPS:
        errors.append("Unsupported grid pitch")
    if c.get("thread", "M6") != "M6":
        errors.append("Unsupported board thread")
    if c.get("mount", "post") != "post" or c.get(
        "mandatory_continuous_axes", ["translation"]
    ) not in ([], ["translation"]):
        errors.append("Requires a single post-mounted translation")

    def available(holes):
        for h in holes:
            if any(min(x, b - x) < edge - _EPS for x, b in zip(h, board)):
                return False
            if any(max(abs(a - b) for a, b in zip(h, other)) <= _EPS for other in busy):
                return False
        return True

    first_free = False
    for reverse in (False, True):
        problems = errors.copy()
        base = (carrier + 180 * reverse) % 360
        direction = -sign if reverse else sign
        travel = round(pitch - phase, 10) if reverse else phase
        anchor = [row, row]
        anchor[i] = edge + sign * (cell + reverse) * pitch
        holes = _holes(anchor, pitch)
        post_edge = min(min(x, b - x) for x, b in zip(anchor, board)) - width / 2
        free = available(holes)
        if post_edge < margin - _EPS:
            problems.append("Insufficient post edge clearance")
        if not free:
            problems.append("Post holes occupied or outside usable board")
        if not reverse:
            first_free = free and post_edge >= margin - _EPS
        else:
            if locked or not c.get("allow_reindex", True):
                problems.append("Reindexing forbidden")
            if locked or not c.get("allow_reverse", True):
                problems.append("Reversal forbidden")
            if not first_free:
                problems.append("Reverse coverage requires two available adjacent post sites")
            if not grid["reversible"] or grid["negative_from_next_mm"] is None:
                problems.append("No verified reverse mounting")
        if base not in allowed:
            problems.append("Base yaw forbidden")
        feed = ("+" if direction > 0 else "-") + "XY"[i]
        if axis and axis not in (feed, feed[1]):
            problems.append("Feed direction forbidden")
        displacement = [0.0, 0.0]
        displacement[i] = direction * travel
        yield dict(
            orientation="reverse" if reverse else "forward",
            anchor_mm=anchor,
            holes_mm=holes,
            post_edge_mm=post_edge,
            base_yaw_deg=base,
            carrier_yaw_deg=carrier,
            feed=feed,
            reading_mm=travel,
            displacement_mm=displacement,
            remaining_mm=round(float(grid["positive_mm"][1]) - travel, 10),
            reasons=problems,
        )
