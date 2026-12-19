"""Mechanical reference frames for fixed supports. All lengths are in mm."""

from copy import deepcopy
from fractions import Fraction as Q

from hksop.language import core


def _wing(wall):
    def holes(rows):
        return [[x, 0, s] if wall else [x, s, 0] for x in (-Q(25, 2), Q(25, 2)) for s in rows]

    return dict(
        direction=[0, -1, 0] if wall else [0, 0, -1],
        selected_mm=holes([25, 50]),
        spare_mm=holes([Q(75, 2)]),
    )


_PARTS = {
    "VB6-R4": dict(
        family="VB6",
        revision="R4",
        step_sha256="8914c146f18e544ead45e10e4f96c596a2ac0019cbb2b56126c196f9aa09d425",
        material="316L",
        finish="demagnetized, passivated",
        bounds_mm=[-20, 0, 0, 20, Q(125, 2), Q(125, 2)],
        datum_mm=[0, 0, 0],
        datum="Mid-width at intersection of bottom and wall mounting faces",
        faces=dict(base=_wing(False), wall=_wing(True)),
        grid_edge_mm=Q("12.5"),
        screw_standard="ISO 4762",
        wing_thickness_mm=9,
        nominal_chamfer_gap_mm=Q("0.65"),
        row_pitch_mm=Q(25, 2),
        column_pitch_mm=25,
        screw_count=8,
        nominal_projection_mm=9,
        closed_solid_assembly=True,
        limitations=(
            "Use only rows 25 and 50 on the nominal 25 mm grid. Reserve both sides of "
            "tapped holes. Verify remaining web, tool access, load and stiffness."
        ),
    ),
    "OBJ-P3-S4": dict(
        family="OBJ-P3-S4",
        revision="R1",
        source_revision="OBJ-P3-review-1",
        step_sha256="a9e5ce029d3e65d9a63108c0171b93093a8816937ffb451955eda2b860706dc0",
        kit_skus=["WPC2-S4", "OBJ-P3"],
        step_bounds_mm=[-Q("119.5"), -Q("50.7062"), 15, Q("34.4502"), Q("34.4502"), Q("170.5")],
        # Outward rounding to 1 um. Includes screws, excludes board and upper arm.
        bounds_mm=[-Q("119.5"), -Q("50.707"), 15, Q("34.451"), Q("34.451"), Q("170.5")],
        datum_mm=[-Q("87.5"), 0, Q("162.5")],
        datum="Center of four mounting holes on the underside of the board",
        faces=dict(
            underside=dict(
                direction=[0, 0, 1],
                selected_mm=[
                    [x, y, Q("162.5")]
                    for x in (-Q("112.5"), -Q("62.5"))
                    for y in (-Q("12.5"), Q("12.5"))
                ],
                spare_mm=[],
            ),
        ),
        screw_count=4,
        nominal_projection_mm=8,
        axis=[0, 0, -1],
        optical_datums_mm=dict(
            upper_waveplate=[0, 0, Q("123.6")],
            lower_waveplate=[0, 0, Q("101.4")],
            objective=[0, 0, 45],
        ),
        closed_solid_assembly=False,
        limitations=(
            "Combined envelope including screws, excluding board and upper arm. "
            "Open surfaces and reference objective. Check shared threads, retention, "
            "preload and drive synchronization before considering suspended use."
        ),
    ),
}


def get(sku):
    core.check(isinstance(sku, str) and sku in _PARTS, "Unknown mechanical support")
    return dict(
        sku=sku,
        kind="support",
        status="review",
        grid_pitch_mm=25,
        through_mm=Q("6.4"),
        counterbore_mm=Q("11.25"),
        counterbore_depth_mm=6,
        screw="M6x12",
        manufacturing_released=False,
        **deepcopy(_PARTS[sku]),
    )


def _matches(actual, expected):
    # JSON bools must not compare equal to 0 or 1, even within a hole pattern.
    if isinstance(actual, list):
        return (
            isinstance(expected, list)
            and len(actual) == len(expected)
            and all(_matches(a, b) for a, b in zip(actual, expected, strict=True))
        )
    if isinstance(actual, dict):
        return (
            isinstance(expected, dict)
            and actual.keys() == expected.keys()
            and all(_matches(v, expected[k]) for k, v in actual.items())
        )
    return actual == expected and isinstance(actual, bool) == isinstance(expected, bool)


def select(filters):
    return [
        row
        for row in map(get, sorted(_PARTS))
        if all(k in row and _matches(row[k], v) for k, v in filters.items())
    ]


def check_part(sku, filters):
    row = get(sku)
    unknown = sorted(filters.keys() - row.keys())
    conflicts = sorted(k for k in filters.keys() & row.keys() if not _matches(row[k], filters[k]))
    return dict(
        sku=sku,
        kind="support",
        state="fail" if conflicts else "unknown" if unknown else "pass",
        scope="requested nominal support fields only",
        conflicts=conflicts,
        unknown=unknown,
        manufacturing_released=False,
    )


def support_map(request):
    """Translate the STEP frame. Selected holes assume a matching grid phase.

    Hole centers lie on the target board surfaces. Directions point into the boards.
    The plan rectangle is centered on the projected bounds, not the mounting datum.
    """
    core.keys(request, "sku", "instance values")
    row = get(request["sku"])
    instance = core.ident(request.get("instance", "support"))
    values = request.get("values", {})
    core.keys(values, "", "offset_mm")
    offset = values.get("offset_mm", [0, 0, 0])
    core.check(isinstance(offset, list) and len(offset) == 3, "Expected offset_mm [dx,dy,dz]")
    offset = [core.number(d) for d in offset]

    def shift(point):
        return [x + d for x, d in zip(point, offset, strict=True)]

    lo = shift(row["bounds_mm"][:3])
    hi = shift(row["bounds_mm"][3:])
    center = [(lo[i] + hi[i]) / 2 for i in (0, 1)]

    def port(point):
        return dict(offset_mm=[point[i] - center[i] for i in (0, 1)])

    faces = deepcopy(row["faces"])
    for face in faces.values():
        for key in ("selected_mm", "spare_mm"):
            face[key] = [shift(point) for point in face[key]]
    placement = dict(
        offset_mm=offset,
        datum_mm=shift(row["datum_mm"]),
        bounds_mm=lo + hi,
        center_mm=center,
        faces=faces,
    )
    ports = dict(post=port(placement["datum_mm"]))
    if "optical_datums_mm" in row:
        datums = {name: shift(p) for name, p in row["optical_datums_mm"].items()}
        placement.update(optical_datums_mm=datums, axis=row["axis"].copy())
        ports["axis"] = port(datums["objective"])
    node = dict(
        id=instance,
        kind=row["sku"],
        size_mm=[hi[i] - lo[i] for i in (0, 1)],
        ports=ports,
    )
    return dict(
        record=row,
        placement=placement,
        layout_node=node,
        manufacturing_released=False,
    )
