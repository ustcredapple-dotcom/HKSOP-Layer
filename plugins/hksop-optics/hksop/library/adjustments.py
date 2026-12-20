"""Review a mechanical preset in its local CAD frame, without admitting it to placement."""

from copy import deepcopy
from functools import lru_cache
from math import cos, radians, sin
from pathlib import Path

from hksop.language import core
from hksop.library import motion, nominal


@lru_cache(maxsize=1)
def _catalog():
    doc = core.loads(Path(__file__).with_name("adjustments.json").read_text(encoding="utf-8"))
    core.check(doc["format"] == "HKSOP-Adjustments/1", "Unsupported adjustment catalog")
    parts = {}
    for sku, part in doc["parts"].items():
        vertical = doc["upright"] if part["axis"] == "yaw" else {}
        row = dict(doc["common"] | vertical | part, sku=sku)
        row["limitations"] = doc["common"]["limitations"] + part["limitations"]
        core.check(
            row["status"] == "blocked" and not row["manufacturing_released"],
            "Expected review-only adjustment",
        )
        parts[sku] = row
    return parts


def get(sku):
    core.check(isinstance(sku, str) and sku in _catalog(), "Unknown adjustment")
    return deepcopy(_catalog()[sku])


def select(filters):
    return [get(k) for k, row in _catalog().items() if nominal.matches(row, filters)]


def check_part(sku, filters):
    row = get(sku)
    return dict(
        nominal.check_part(row, filters), status=row["status"], limitations=row["limitations"]
    )


def specification(row):
    """Single unloaded stroke. Full azimuth requires a separate mounting decision."""
    bases = row["bases"]
    return dict(
        axis=row["axis"],
        mode=row["mode"],
        mount=row["mount"],
        range=row["fine_range_deg"],
        top=row["top"],
        stack_mm=row.get("stack_mm"),
        live=row["live"],
        hold=True,
        height_mm=next(iter(bases.values()))["mirror_height_mm"] if len(bases) == 1 else None,
        bases=list(bases),
        reference_heights_mm={k: v["mirror_height_mm"] for k, v in bases.items()},
    )


def _datum(row, coarse, angle, clock):
    """Return the mechanical setting for one coarse datum, or None if unavailable."""
    if row["mount"] == "side":
        return {} if clock is None else None
    slot = (coarse + row["slot_zero_deg"]) % 360
    if row["mount"] == "post":
        for pair in row["post_pairs_deg"]:
            foot = (coarse - pair) % 360
            if foot in row["post_clocks_deg"] and clock in (None, foot):
                return dict(
                    post_clock_deg=foot,
                    post_pair_deg=pair,
                    slot_azimuth_deg=slot,
                    side_port_deg=row["side_ports_deg"][0],
                )
        return None
    if clock is not None:
        return None
    # Prefer the port farther from the four M6 heads. Choose SideA on ties.
    port = max(row["side_ports_deg"], key=lambda pos: abs((angle + pos) % 90 - 45))
    hole = row["coarse_deg"].index(coarse) + 1
    return dict(lock_hole=f"M4-{hole}", slot_azimuth_deg=slot, side_port_deg=port)


def _settings(row, target, clock):
    yaw = row["axis"] == "yaw"
    angle = core.number(target["value"])
    if yaw:
        angle %= 360
    lo, hi = row["fine_range_deg"]
    for coarse in row["coarse_deg"]:
        fine = angle - coarse
        if yaw:
            fine = (fine + 180) % 360 - 180
        if not lo <= fine <= hi:
            continue
        datum = _datum(row, coarse, angle, clock)
        if datum is None:
            continue
        # Use exact rational degrees for the inclusive working stops and hole choices.
        a = radians(angle)
        normal = [-sin(a), cos(a), 0] if yaw else [0, cos(a), sin(a)]
        for base, interface in row["bases"].items():
            if target.get("base", base) != base:
                continue
            if any(
                k in target and target[k] != interface[f]
                for k, f in (
                    ("height_mm", "mirror_height_mm"),
                    ("adapter_face_mm", "adapter_face_mm"),
                )
            ):
                continue
            yield dict(
                base=base,
                coarse_deg=coarse,
                fine_deg=fine,
                angle_deg=angle,
                normal=normal,
                step_pose_matches=base == row["step_base"]
                and coarse == row["step_coarse_deg"]
                and angle == row["step_angle_deg"],
                **datum,
                **interface,
            )


def adjustment_map(request):
    """Translate an absolute mechanical target into every valid unloaded preset."""
    row = get(request["sku"])
    target = request["requirements"]
    core.keys(
        target,
        "axis value",
        "post_clock_deg adapter_face_mm live mount base top height_mm stack_mm accuracy mode",
    )
    clock = None
    if "post_clock_deg" in target:
        clock = core.number(target["post_clock_deg"])
        core.check(clock in (0, 90, 180, 270), "Invalid post clock")
    for field in ("height_mm", "adapter_face_mm"):
        if field in target:
            core.check(core.number(target[field]) >= 0, f"Invalid {field}")
    # Screen common requirements independently of the engineering hold. Mechanical
    # position and per-base height are checked together below, never pooled.
    shared = {
        k: v
        for k, v in target.items()
        if k not in ("post_clock_deg", "adapter_face_mm", "height_mm")
    }
    spec = specification(row)
    shared["value"] = 0
    test = motion.evaluate(dict(spec, hold=False), shared)
    settings = list(_settings(row, target, clock))
    reasons = test["reasons"]
    if not settings:
        reasons.append("No matching datum, working angle and interface height")
    if test["state"] == "incompatible":
        settings = []
    return dict(
        sku=row["sku"],
        record_id=row["record_id"],
        state=row["status"],
        geometry_state=test["state"] if settings else "incompatible",
        settings=settings,
        reasons=reasons,
        limitations=row["limitations"],
        scope="Single-axis unloaded mechanical geometry only. No optical clearance, lock or placement approval.",
        manufacturing_released=False,
    )
