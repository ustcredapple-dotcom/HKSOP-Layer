"""Screen complete installed kit records before any placement or STEP transfer.

The index describes an assembly, not interchangeable parts. No substitution,
mechanical actuation, or CAD verification is performed by this query.
"""

from copy import deepcopy
from fractions import Fraction as Q
from math import isfinite

from hksop.language import core
from hksop.library import catalog, motion, records

_KINDS = {
    "mirror": {"mirror"},
    "lens": {"lens", "lens_filter"},
    "pbs": {"beamsplitter"},
    "sampler": {"beamsplitter"},
    "hwp": {"waveplate"},
    "qwp": {"waveplate"},
    "isolator": {"isolator"},
}
# Legacy BOM rows sometimes use the vendor as their kind. These are holder
# identities, not a table of substitutions between optics and holders.
_HOLDERS = {
    "FLFT1A": {"lens"},
    "PCMS05": {"pbs"},
    "PCMS1": {"pbs"},
    "CRM-1AS": {"hwp", "qwp"},
    "CMRM05S": {"hwp", "qwp"},
    "ISOC1": {"isolator"},
}
_ROLES = {
    "mount": {"mount", "holder", "mirror_mount"},
    "base": {"base", "post"},
    "adjustment": {"adjustment"},
}


def _number(value):
    if type(value) in (int, Q):
        return Q(value)
    if type(value) is float and isfinite(value):
        return Q(str(value))
    return None


def _role(row, parts):
    for role, kinds in _ROLES.items():
        if row["kind"] in kinds:
            return role
    if row["brand"] == "Custom" and row["model"].startswith("ZZ-POST-"):
        return "base"
    if row["brand"] == "LBTEK" and row["model"] in _HOLDERS:
        return "mount"
    if parts.get(row["model"], {}).get("kind") == "mount":
        return "mount"
    return None


def _registration(spec, step, optic, size, reject, pending):
    if spec is None:
        pending.append("No optical solid registration for this assembly")
        return
    core.keys(spec, "step_sha256 members clear_radius_mm")
    ids = spec["members"]
    if not (
        isinstance(ids, list)
        and 0 < len(ids) <= 8
        and all(type(i) is int and i >= 0 for i in ids)
        and len(set(ids)) == len(ids)
    ):
        reject.append("Invalid optical solid indices")
    if step and spec["step_sha256"] != step["sha256"]:
        reject.append("Optical registration belongs to another STEP")
    radius = _number(spec["clear_radius_mm"])
    if radius is None or radius <= 0:
        reject.append("Invalid clear radius")
    elif any(2 * radius > limit for limit in (size, optic.get("clear_mm")) if limit is not None):
        reject.append("Clear radius exceeds the registered optic or catalog aperture")


def _installed(kit, bom, kind, sku, optic, reject, pending):
    slots = kit["physics"].get("opticalSlots", [])
    expected = {kind, "waveplate"} if kind in ("hwp", "qwp") else {kind}
    if len(slots) != 1 or slots[0].get("type") not in expected:
        pending.append("Need one unambiguous optical slot of the requested type")
        return None, None
    slot = slots[0]
    if slot.get("quantity", 1) != 1:
        pending.append("Optical slot requires individual component bindings")
    key = slot.get("replacesComponentId")
    if not key or key not in bom:
        pending.append("No installed SKU linked to this slot in the assembly BOM")
    else:
        part = bom[key]
        if part["brand"] != "LBTEK" or part["model"] != sku or part["type"] != "part":
            reject.append(f"Installed {part['model']} differs from LBTEK {sku}. No STEP reuse")
    size = _number(
        slot.get("edgeMm") if kind == "pbs" and "edgeMm" in slot else slot.get("diameterMm")
    )
    catalog_size = optic.get("edge_mm" if kind == "pbs" else "diameter_mm")
    if catalog_size is not None:
        if size is None:
            pending.append("Missing slot size")
        elif size != catalog_size:
            reject.append("Optic and slot dimensions differ")
    elif optic.get("sleeve"):
        if not slot.get("sleeve"):
            pending.append("Missing waveplate sleeve interface")
        elif slot["sleeve"] != optic["sleeve"]:
            reject.append("Waveplate sleeve mismatch")
    else:
        pending.append("Missing catalog envelope for this optic")
    if "thicknessMm" in slot:
        if "thickness_mm" not in optic:
            pending.append("No catalog thickness to compare with seat")
        elif _number(slot["thicknessMm"]) != optic["thickness_mm"]:
            reject.append("Optic thickness mismatch")
    return key, size


def _stack(kit, bom, parts, requirements, reject, pending):
    roles = {}
    data = kit["interfaces"]
    for role in _ROLES:
        explicit = data.get(role + "Id")
        choices = [key for key, row in bom.items() if _role(row, parts) == role]
        if explicit is not None:
            if explicit not in bom or _role(bom[explicit], parts) not in (role, None):
                reject.append(f"Invalid {role} binding in kit BOM")
                continue
            choices = [explicit]
        if (
            not choices
            and role == "adjustment"
            and not ("motion" in requirements or role in requirements)
        ):
            continue
        if len(choices) != 1:
            pending.append(f"Missing or ambiguous installed {role} in this assembly")
            continue
        key = choices[0]
        child = bom[key]
        roles[role] = key
        if role in requirements and requirements[role] not in (key, child["model"]):
            reject.append(f"Different {role} installed: {key}")
        if role == "mount" and child["brand"] == "Kungshu":
            pending.append("Unverified mount proxy cannot certify this mechanical interface")
    if len(set(roles.values())) != len(roles):
        reject.append("One component cannot fill multiple mechanical roles")
    return roles


def _datum(data, kind):
    """Verify availability of the same frame data used by scene.resolve."""

    def xy(point):
        return isinstance(point, dict) and all(
            _number(point.get(axis)) is not None for axis in ("xMm", "yMm")
        )

    holes = data.get("mountingHoleOffsetsMm")
    if not isinstance(holes, list) or not holes or not all(map(xy, holes)):
        return False
    if not xy(data.get("opticalCenterMm")) or data.get("opticalDatumVerified") is not True:
        return False
    if kind in ("pbs", "sampler"):
        ports = data.get("openPortsLocalDeg")
        return (
            _number(data.get("pbsDiagonalAngleLocalDeg")) is not None
            and isinstance(ports, list)
            and all(_number(a) is not None for a in ports)
            and len({_number(a) % 360 for a in ports}) >= 3
        )
    key = "opticalFrontNormalDeg" if kind == "mirror" else "opticalSurfaceAngleDeg"
    return _number(data.get(key)) is not None


def _screen(index, kit, blocked, kind, sku, parts, audit, req):
    reject, pending = [], []
    if audit["state"] != "pass":
        (reject if audit["state"] == "fail" else pending).extend(audit["issues"])
    if blocked:
        reject.append("BOM on hold: " + ", ".join(blocked))
    if kit["status"] != "review" or kit["geometry"].get("placementAllowed") is not True:
        pending.append("No reviewed placement for this kit")
    ops = kit["physics"].get("candidate_operations")
    if (
        kit["kind"] not in _KINDS[kind]
        or "kit_map" in kit["physics"]
        or (ops and "bench_" + kind not in ops)
    ):
        reject.append("Kit is incompatible with the requested operation")
    data = kit["interfaces"]
    height = _number(data.get("opticalAxisHeightMm"))
    if height is None or height <= 0 or not _datum(data, kind):
        pending.append("Missing mounting pattern or verified optical datum")
    if "height_mm" in req and height is not None and height != _number(req["height_mm"]):
        reject.append("Optical axis height mismatch")
    steps = [a for a in kit["assets"] if a["role"] == "step"]
    step = steps[0] if len(steps) == 1 else None
    if step is None:
        pending.append("Need exactly one complete assembly STEP")
    else:
        records.filename(step)

    bom = {line["id"]: index[line["id"]] for line in kit["bom"]}
    optic = parts.get(sku, {})
    installed, size = _installed(kit, bom, kind, sku, optic, reject, pending)
    registered = data.get("opticalRegistration")
    optical = req.get("optical", registered)
    if registered is not None and registered != optical:
        reject.append("Conflicting optical registration")
    _registration(optical, step, optic, size, reject, pending)
    roles = _stack(kit, bom, parts, req, reject, pending)
    if installed in roles.values():
        reject.append("Optic cannot serve as its own mount or support")
    for line in kit["bom"]:
        if line["id"] in (*roles.values(), installed) and line["quantity"] != 1:
            pending.append("Ambiguous component count for " + line["id"])
    holder = bom.get(roles.get("mount"))
    if holder:
        sku_mount = holder["model"]
        if sku_mount in _HOLDERS and kind not in _HOLDERS[sku_mount]:
            reject.append("Holder family incompatible with the requested operation")
        mount = parts.get(sku_mount, {})
        if mount.get("diameter_mm") and size and size != mount["diameter_mm"]:
            reject.append("Mount and optical slot diameter mismatch")

    adjustment = bom.get(roles.get("adjustment"))
    response = None
    spec = adjustment["interfaces"].get("motion") if adjustment else None
    if "motion" in req and adjustment:
        if not spec:
            pending.append("No motion data for installed adjustment")
        else:
            response = motion.evaluate(spec, req["motion"])
            if response["state"] != "candidate":
                (pending if response["state"] == "unknown" else reject).extend(response["reasons"])
    state = "rejected" if reject else "pending" if pending else "candidate"
    row = dict(
        record=kit["id"],
        revision=kit["revision"],
        state=state,
        reasons=reject + pending,
        auto_eligible=state == "candidate",
        manufacturing_released=False,
    )
    if state != "rejected":
        row.update(
            mount=roles.get("mount"),
            base=roles.get("base"),
            adjustment=roles.get("adjustment"),
            optical=optical,
            step_sha256=step["sha256"] if step else None,
            bom=[
                dict(line, model=bom[line["id"]]["model"], revision=bom[line["id"]]["revision"])
                for line in kit["bom"]
            ],
            evidence=dict(
                installed=installed,
                slot_size_mm=size,
                height_mm=height,
                motion=response,
                motion_scope="Travel capacity only. Static STEP pose unchanged.",
                motion_spec=spec,
                installed_sku=bom[installed]["model"] if installed in bom else None,
                catalog_source=optic.get("source"),
                band_nm=optic.get("band_nm"),
                registration="library" if registered else "request" if optical else None,
            ),
            limitations=kit["limitations"],
        )
    return row


def candidates(index, kind, sku, *, requirements=None):
    """Filter a records.index by installed glass and hardware, in stable ID order.

    Requirements: wavelength_nm, record, optical (same as a scene registration),
    height_mm, mount/base/adjustment (BOM ID or exact model), motion (one
    library.motion target). Motion tests travel, never a new pose of the STEP.
    Missing wavelength or registration prevents automatic selection.
    """
    core.check(isinstance(kind, str) and kind in _KINDS, "Unsupported optical operation")
    core.label(sku)
    req = {} if requirements is None else requirements
    core.keys(req, "", "wavelength_nm record optical height_mm mount base adjustment motion")
    for key in ("record", "mount", "base", "adjustment"):
        if key in req:
            core.label(req[key])
    if "height_mm" in req:
        height = _number(req["height_mm"])
        core.check(height is not None and height > 0, "Invalid required optical height")
    if "motion" in req:
        target = req["motion"]
        core.check(
            isinstance(target, dict)
            and target.get("axis") in ("yaw", "pitch", "translation")
            and _number(target.get("value")) is not None,
            "Expected motion axis and value",
        )
    parts = catalog.catalog()
    audit = catalog.check_part(sku, kind, req.get("wavelength_nm"))
    holds = records.blockers(index)
    keys = (
        [req["record"]]
        if "record" in req
        else sorted(
            k for k, row in index.items() if row["type"] == "kit" and row["kind"] in _KINDS[kind]
        )
    )
    result = dict(
        options=[],
        rejected=[],
        pending=[],
        catalog_check=audit,
        scope="Installed BOM and declared STEP registration only. Recheck assets, geometry, motion and optical paths before use.",
        manufacturing_released=False,
    )
    for key in keys:
        kit = index.get(key)
        if kit is None or kit["type"] != "kit":
            state = "pending" if kit is None else "rejected"
            row = dict(
                record=key,
                state=state,
                reasons=["Unknown or non-kit record"],
                auto_eligible=False,
                manufacturing_released=False,
            )
        else:
            row = _screen(index, kit, holds[key], kind, sku, parts, audit, req)
        result["options" if row["auto_eligible"] else row["state"]].append(row)
    return deepcopy(result)
