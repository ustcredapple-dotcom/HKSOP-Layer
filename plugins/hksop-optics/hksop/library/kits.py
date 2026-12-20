"""Fixed HKSOP kit poses. Only measured or explicitly supplied response data belong in maps."""

import re
from copy import deepcopy
from fractions import Fraction as Q
from functools import lru_cache
from pathlib import Path

from hksop.language import core
from hksop.library.aperture import factor as aperture_factor

_NOTES = {
    "VB6": "Vertical board on two VB6-R4 brackets. Simplified M4 engagement for fit checks. Keep the output above the main board.",
    "CT20": "Terminal at the inlet of the balanced straight seat. Beam contact needs review. Verify heat and incidence.",
    "ND": "Internal overlaps pending review. Use calibrated transmission at the installed angle and wavelength.",
    "PEM": "Reference head envelope. Supply the instantaneous retardance and axis for polarization.",
    "CH": "Static wheel phase or head removed. Review internal overlaps and beam contacts before use.",
    "DMT": "Square adapter with stop. Check internal overlaps, clamp, coating and walk-off.",
    "WPC2": "Underside only. Ideal plates at a common optical datum. Check screw engagement and plate order.",
    "OBJ-P3": "Side mount. Reference objective only. Aperture, preload, retention and synchronous drive unverified.",
    "XYC1": "Circular reference aperture. Check XY travel, retainer engagement and open CAD surfaces.",
    "FM01": (
        "Seat the fixed TMF-90 base against the FM01-R2 shoulder for nominal 45° yaw. "
        "Check seating, return repeatability and sweep clearance in the installed layout."
    ),
    "AC": "Unloaded preset only. Verify the retainer and the installed filter.",
    "LL-UMA1": "S5 indexing. Open CAD surfaces. Verify pin fit, filter retention, trim and locking.",
}


@lru_cache(maxsize=1)
def _parts():
    data = core.loads(Path(__file__).with_name("standard_kits.json").read_text(encoding="utf-8"))
    core.check(data["format"] == "HKSOP-StandardKits/1", "Unsupported standard kit library")
    for sku, item in data["parts"].items():
        family = item["family"]
        core.check(re.fullmatch("[0-9a-f]{64}", item["step_sha256"]), "Invalid kit digest")
        holes = item["holes_mm"]
        core.check(
            len(holes) == (8 if family in {"CH", "VB6"} else 4)
            and len({tuple(h) for h in holes}) == len(holes),
            "Incomplete kit",
        )
        if "mount_face" not in item and family != "VB6":
            core.check(item["datum_mm"][2] == Q(125, 2), "Unexpected board height")
        legacy_axis = (
            [0, -1, 0] if family == "XYC1" else [0, 1, 0] if sku.endswith("-LP") else [-1, 0, 0]
        )
        incident = item.get("incident", legacy_axis)
        core.check(len(incident) == 3 and sum(t * t for t in incident) == 1, "Bad incident axis")
        if family == "FM01":
            # Shortest on-axis distance to the retaining ring in each assembled pose.
            item["housing_radius_mm"] = Q(51618 if sku == "FM-IN" else 149485, 10000)
        n = item["normal"]
        dirs = {}
        if sku not in {"FM-IN", "CT20", "CH-CLOSED", "VB6-F45"}:
            dirs["T"] = incident
        if n is None:
            core.check(
                sku in {"FM-OUT", "CH-OUT"} and item["aperture_mm"] is None,
                "Missing optical surface",
            )
        else:
            dot = sum(x * y for x, y in zip(n, incident, strict=True))
            core.check(
                dot < 0 and abs(sum(x * x for x in n) - 1) < Q(1, 10**8), "Bad surface normal"
            )
            core.check(
                (item["aperture_mm"] is None if family == "OBJ-P3" else item["aperture_mm"] > 0),
                "Missing aperture",
            )
            if family in {"FM01", "AC", "LL-UMA1", "DMT", "VB6"}:
                norm2 = sum(x * x for x in n)
                dirs["R"] = [x - 2 * dot * y / norm2 for x, y in zip(incident, n)]
        item.update(
            sku=sku,
            kind="kit",
            operation="bench_kit",
            incident=incident,
            directions=dirs,
            status="review",
            limitations=_NOTES[family],
            manufacturing_released=False,
        )
    return data["parts"]


def get(sku):
    core.check(isinstance(sku, str) and sku in _parts(), "Unknown standard kit")
    return deepcopy(_parts()[sku])


def _matches(actual, expected):
    if isinstance(actual, (list, dict)):
        return core.dumps(actual) == core.dumps(expected)
    return actual == expected and isinstance(actual, bool) == isinstance(expected, bool)


def select(filters):
    return [
        get(k)
        for k, row in sorted(_parts().items())
        if all(key in row and _matches(row[key], value) for key, value in filters.items())
    ]


def check_part(sku, filters):
    row = get(sku)
    unknown = sorted(set(filters) - row.keys())
    conflicts = sorted(k for k in filters.keys() & row.keys() if not _matches(row[k], filters[k]))
    return dict(
        sku=sku,
        kind="kit",
        state="fail" if conflicts else "unknown" if unknown else "pass",
        scope="requested nominal kit fields only",
        conflicts=conflicts,
        unknown=unknown,
        manufacturing_released=False,
    )


def bind(sku, maps, instance="station"):
    row = get(sku)
    core.ident(instance)
    core.check(core.ids(maps), "Specify at least one kit map")
    return {
        "format": "HKSOP-Components/1",
        "id": f"kit-{sku}-{instance}@1",
        "types": {
            sku: {
                "params": {"kit": sku, "step_sha256": row["step_sha256"]},
                "factors": {},
                "source": row["step_sha256"],
                "note": row["limitations"],
            }
        },
        "instances": {instance: {"type": sku, "maps": list(maps), "bind": {}}},
    }


def node(row, instance):
    """Conservative plan rectangle about its own center, with distinct optical and post ports."""
    x, y, _, u, v, _ = row["bounds_mm"]
    if row["family"] == "FM01":
        # Outward rounding of the continuous 90-degree swept envelope, both end poses included.
        x, y, u, v = (
            min(x, -Q(35, 2)),
            min(y, -Q(3535, 100)),
            max(u, Q(3472, 100)),
            max(v, Q(35, 2)),
        )
    cx, cy = (x + u) / 2, (y + v) / 2
    a, b, _ = row["datum_mm"]
    x0, y0 = row.get("post_mm", row.get("mount_center_mm", [0, 0]))[:2]
    return dict(
        id=instance,
        kind=row["sku"],
        size_mm=[u - x, v - y],
        ports={"post": {"offset_mm": [x0 - cx, y0 - cy]}, "axis": {"offset_mm": [a - cx, b - cy]}},
    )


def kit_map(request):
    """Construct a ready-to-trace nominal ray, with no assumed coating performance."""
    row = get(request["sku"])
    instance = core.ident(request.get("instance", "station"))
    values = dict(dx=0, da=0, dh=0, db=0) | request.get("values", {})
    optics = request.get("optics", {})
    core.keys(
        optics,
        "",
        "center_um beam_radius_um trim_urad eta reflectance aperture axis retardance_deg hwp qwp order focal",
    )
    params = dict(fields=list(values), kit=row["sku"], **optics)
    outputs = list(row["directions"])
    vectors = {"I": {"v": values}, **{k: {} for k in outputs}}
    mapping = {
        "op": "bench_kit",
        "in": ["I"],
        "out": outputs,
        "params": params,
        "hardware": instance,
    }
    doc = {
        "format": "HKSOP/0.7",
        "id": "StandardKit",
        "mode": "candidate",
        "root": "K",
        "vectors": vectors,
        "maps": {"K": mapping},
    }
    return dict(
        record=row,
        layout_node=node(row, instance),
        request={"document": doc},
        manufacturing_released=False,
    )


def piezo_target(request):
    """First-order contact displacements only, in the installed reference frame."""
    row = get(request["sku"])
    core.check(row["family"] == "OBJ-P3", "No three-point drive on this kit")
    values = request["values"]
    core.keys(values, "z_um rx_deg ry_deg")
    z, x, y = (core.number(values[k]) for k in ("z_um", "rx_deg", "ry_deg"))
    core.check(
        abs(z) <= 50 and max(abs(x), abs(y)) <= Q(1, 10), "Outside the reviewed example window"
    )
    # For a right-handed small rotation, dz = alpha * y - beta * x.
    shifts = {
        k: z + 1000 * core.PI * (x * v - y * u) / 180
        for k, (u, v) in zip("ABC", row["contacts_xy_mm"], strict=True)
    }
    return dict(
        sku=row["sku"],
        delta_um=shifts,
        positive="+Z",
        scope="Relative to assembled zero. No step counts, travel or synchronization guarantee.",
        manufacturing_released=False,
    )


def aperture(mapping):
    """Conservative projected footprint in the installed nominal plane, in micrometres."""
    p = mapping["params"]
    row = get(p["kit"])
    src = mapping["in"][0]
    # The exact inclusive graph inequality bounds the geometric footprint.
    # Point evaluation additionally enforces strict equality exclusion, q and loss.
    radius = Q(str(aperture_factor())) * max(
        p.get("beam_radius_um", 0), 1000 * p.get("aperture", {}).get("radius_mm", 0)
    )
    constraints = []

    def require_disc(x, y, limit, label):
        core.check(limit >= 0, "Beam exceeds " + label)
        constraints.append(
            dict(
                use="domain",
                at=src,
                source=row["sku"] + " " + label,
                lhs=["+", ["*", x, x], ["*", y, y]],
                cmp="<=",
                rhs=limit * limit,
            )
        )

    if "housing_radius_mm" in row:
        x, y = (["scale", 1, "um", "1", src + "." + field] for field in ("dx", "dh"))
        require_disc(x, y, row["housing_radius_mm"] * 1000 - radius, "housing clearance")
    if row["aperture_mm"] is None:
        return constraints
    center = p.get("center_um", [0, 0])
    cosine = -Q(1) * sum(a * b for a, b in zip(row["normal"], row["incident"]))
    # A circumscribed disc bounds the footprint of a circular beam at oblique incidence.
    limit = row["aperture_mm"] * 500 - radius / cosine
    coords = []
    for field, offset, scale in zip(("dx", "dh"), center, (1 / cosine, 1)):
        coord = ["-", src + "." + field, offset] if offset != 0 else src + "." + field
        coords.append(["scale", scale, "um", "1", coord])
    require_disc(*coords, limit, "nominal aperture")
    return constraints
