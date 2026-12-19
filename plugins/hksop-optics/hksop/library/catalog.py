"""Offline LBTEK selection and physical-instance bindings for optical designs."""

from copy import deepcopy
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from hksop.language.core import PI, ident, ids, loads

__all__ = ["catalog", "lookup", "select", "check_part", "native_lens", "native_mount"]


@lru_cache(maxsize=1)
def _parts():
    """Verify the single bundled catalog once. Never expose its mutable records."""
    data = loads(Path(__file__).with_name("lbtek.json").read_text(encoding="utf-8"))
    if data["format"] != "HKSOP-Selection/1":
        raise ValueError("Unknown parts catalog format")
    parts = data["parts"]
    for sku, row in parts.items():
        url = urlsplit(row["source"])
        if (
            url.scheme != "https"
            or url.hostname not in {"lbtek.com", "www.lbtek.com", "en.lbtek.com", "m.lbtek.com"}
            or not url.path.startswith("/product/")
        ):
            raise ValueError(f"Invalid manufacturer reference for {sku}")
        if row["kind"] == "mount":
            if row["brand"] != "LBTEK":
                ref = parts.get(row.get("proxy_sku"), {})
                if (
                    row["brand"] != "Kungshu"
                    or row.get("proxy_verified") is not False
                    or ref.get("kind") != "mount"
                    or ref.get("brand") != "LBTEK"
                    or any(
                        row.get(k) != value for k, value in ref.items() if k not in ("brand", "sku")
                    )
                ):
                    raise ValueError(f"Invalid mount proxy for {sku}")
        else:
            lo, hi = row["band_nm"]
            if not 0 < lo <= hi or row["brand"] != "LBTEK":
                raise ValueError(f"Invalid optical entry {sku}")
        row["sku"] = sku
    return parts


def catalog():
    """Return isolated SKU records. Decimal quantities are exact fractions."""
    return deepcopy(_parts())


def lookup(sku):
    """An isolated component record, or None for a non-catalog station."""
    return deepcopy(_parts().get(sku))


def _number(value):
    if type(value) in (int, Fraction):
        return value
    if type(value) is float:
        try:
            return Fraction(str(value))
        except ValueError:  # NaN and infinities cannot match physical quantities.
            pass
    return None


def _criterion(row, name):
    # A literal field such as max_power_w can itself have a minimum requirement.
    if name not in row and name.startswith(("min_", "max_")):
        return name[:4], row.get(name[4:])
    return None, row.get(name)


def _matches(row, name, requested):
    bound, actual = _criterion(row, name)
    if actual is None or requested is None:
        return False
    if type(actual) in (int, Fraction):
        target = _number(requested)
        if target is None:
            return False
        if bound == "min_":
            return actual >= target
        if bound == "max_":
            return actual <= target
        return actual == target
    if bound or type(requested) is not type(actual):
        return False
    if isinstance(actual, list):
        return len(actual) == len(requested) and all(
            _number(v) is not None and v == _number(t) for v, t in zip(actual, requested)
        )
    return actual == requested


def select(kind, wavelength_nm, **filters):
    """Match an inclusive wavelength band and exact, min_ or max_ filters.

    For a mechanical mount the wavelength may be None. Unspecified catalog
    quantities never satisfy a filter. Results have deterministic SKU order.
    """
    wave = _number(wavelength_nm)
    if not (kind == "mount" and wavelength_nm is None) and (wave is None or wave <= 0):
        return []
    found = []
    for sku, row in _parts().items():
        if row["kind"] != kind:
            continue
        if kind != "mount":
            lo, hi = row["band_nm"]
            if not lo <= wave <= hi:
                continue
        if all(_matches(row, name, value) for name, value in filters.items()):
            found.append(sku)
    return sorted(found)


def check_part(sku, kind, wavelength_nm, **filters):
    """Audit one requested assignment using the same criteria as select().

    A known contradiction outweighs missing information. A match checks only
    the supplied catalog quantities. Proxy mounts always need physical review.
    """
    if not isinstance(kind, str) or not isinstance(sku, str):
        raise ValueError("Expected a component kind and an SKU")
    wave = _number(wavelength_nm)
    row = _parts().get(sku)
    conflicts, pending = [], []
    if wave is None:
        if wavelength_nm is not None or kind != "mount":
            pending.append("missing or invalid wavelength in nm")
    elif wave <= 0:
        conflicts.append("wavelength must be positive")
    if row is None:
        pending.append("unknown SKU")
    else:
        if kind != row["kind"]:
            conflicts.append(f"expected {kind}, catalog lists {row['kind']}")
        if wave is not None and "band_nm" in row:
            lo, hi = row["band_nm"]
            if not lo <= wave <= hi:
                conflicts.append(f"outside catalog band [{lo}, {hi}] nm")
        for name, requested in sorted(filters.items()):
            _, actual = _criterion(row, name)
            if actual is None or requested is None:
                pending.append(f"missing {name}")
            elif not _matches(row, name, requested):
                conflicts.append(f"incompatible {name}")
        if "proxy_sku" in row:
            pending.append("unverified mount proxy " + row["proxy_sku"])
    return {
        "state": "fail" if conflicts else "unknown" if pending else "pass",
        "scope": "requested catalog fields only",
        "sku": sku,
        "kind": kind,
        "wavelength_nm": float(wave) if isinstance(wave, Fraction) else wave,
        "source": row["source"] if row else None,
        "issues": conflicts + pending,
        "manufacturing_released": False,
    }


def _component(sku, instance, maps, params, note, *, factors=None, bind=None):
    """Several mappings of the same physical component share the same factors."""
    ident(instance)
    if not ids(maps):
        raise ValueError("A component needs a nonempty list of distinct mapping IDs")
    part = _parts()[sku]
    prefix = "mount" if part["kind"] == "mount" else "lbtek"
    return {
        "format": "HKSOP-Components/1",
        "id": f"{prefix}-{sku}-{instance}@1",
        "types": {
            sku: {
                "params": params,
                "factors": factors or {},
                "source": part["source"],
                "note": note,
            }
        },
        "instances": {instance: {"type": sku, "maps": list(maps), "bind": bind or {}}},
    }


def native_lens(sku, wavelength_nm, maps, *, instance="objective"):
    """Bind a thin lens at its nominal design focal length, without dispersion."""
    if sku not in select("lens", wavelength_nm):
        raise ValueError(f"Unsupported lens or wavelength: {sku} at {wavelength_nm} nm")
    part = _parts()[sku]
    note = f"Nominal thin lens at {float(part['design_nm']):g} nm. Dispersion not applied."
    return _component(sku, instance, maps, {"focal": part["focal_mm"]}, note)


def native_mount(sku, maps, *, instance="holder", axis="tip", turns=0, limit_urad=None):
    """Bind one axis. The mirror model applies the optical factor of two once."""
    ident(axis)
    if sku not in select("mount", None):
        raise ValueError(f"Unsupported mount: {sku}")
    part = _parts()[sku]
    turns = _number(turns)
    if turns is None:
        raise ValueError("Expected finite screw turns")
    deg_to_urad = PI * 1_000_000 / 180
    lo, hi = (a * deg_to_urad for a in part["travel_deg"])
    if limit_urad is not None:
        limit = _number(limit_urad)
        if limit is None or not 0 < limit <= min(-lo, hi):
            raise ValueError("Invalid local limit or limit exceeds reference travel")
        lo, hi = -limit, limit
    angle = turns * part["deg_per_turn"] * deg_to_urad
    if not lo <= angle <= hi:
        raise ValueError("Mechanical angle exceeds the modeled range")
    ref = part.get("proxy_sku", sku)
    note = (
        f"{part['brand']} {sku}. Mechanical reference LBTEK {ref}. "
        "Reference data only. No motor or locking-error calibration."
    )
    factor = {
        "role": "control",
        "unit": "urad",
        "value": angle,
        "range": [lo, hi],
        "source": f"{note} {part['source']}",
    }
    return _component(
        sku,
        instance,
        maps,
        {"turn": ["@tilt"]},
        note,
        factors={"tilt": factor},
        bind={"tilt": axis},
    )
