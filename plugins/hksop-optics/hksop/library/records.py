"""Vendor-neutral library contract. A record describes evidence, never a machining release."""

import re
from graphlib import TopologicalSorter

from hksop.language.core import check, keys, label
from hksop.library import adjustments, motion

FORMAT = "HKSOP-Library/1"
ROLES = {
    "step": {"step", "stp"},
    "drawing": {"pdf"},
    "marking": {"dxf", "svg"},
    "dxf": {"dxf"},
    "top": {"svg", "png"},
    "mesh": {"stl", "glb"},
    "reference": {"pdf", "svg", "png", "step", "stp", "dxf", "stl"},
    "evidence": {"json", "txt", "csv", "md"},
}


def filename(asset):
    keys(asset, "role sha256 extension bytes")
    check(asset["extension"] in ROLES.get(asset["role"], set()), "Invalid asset role or extension")
    check(re.fullmatch("[a-f0-9]{64}", label(asset["sha256"])), "Expected lowercase SHA-256")
    check(type(asset["bytes"]) is int and asset["bytes"] > 0, "Invalid asset length")
    return asset["sha256"] + "." + asset["extension"]


def _check_preset(record):
    """A reviewed setting must never be attributed to a different set of solids."""
    preset = adjustments.get(record["physics"]["adjustment_sku"])
    check(
        record["id"] == preset["record_id"]
        and record["kind"] == "adjustment"
        and record["type"] == "kit"
        and record["revision"] == preset["revision"],
        "Adjustment identity mismatch",
    )
    check(
        record["status"] == preset["status"]
        and record["geometry"].get("placementAllowed") is False,
        "Review-only adjustment cannot be placed",
    )
    spec = record["interfaces"].get("motion")
    check(
        spec == adjustments.specification(preset) and spec["hold"] is True,
        "Adjustment motion mismatch",
    )
    for role, field in (("step", "step_sha256"), ("mesh", "mesh_sha256")):
        refs = [a["sha256"] for a in record["assets"] if a["role"] == role]
        check(
            refs == [preset[field]] if role == "step" else not refs or refs == [preset[field]],
            f"Adjustment {role} revision mismatch",
        )


def validate(record):
    keys(
        record,
        "id name revision type kind brand model source physics interfaces geometry bom "
        "assets status limitations manufacturing manufacturing_released",
    )
    for field in ("id", "name", "revision", "kind", "brand", "model"):
        label(record[field])
    check(re.fullmatch("[A-Za-z0-9][A-Za-z0-9_.-]*", record["id"]), "Invalid record ID")
    check(record["type"] in ("part", "kit", "tool"), "Invalid record type")
    for field in ("source", "physics", "interfaces", "geometry", "manufacturing"):
        check(isinstance(record[field], dict), f"Expected object for {field}")
    if "motion" in record["interfaces"]:
        motion.validate(record["interfaces"]["motion"])
    label(record["source"].get("id"))
    check(record["manufacturing_released"] is False, "Library intake cannot release machining")
    check(record["status"] in ("review", "reference", "blocked"), "Invalid status")
    for field in ("assets", "bom", "limitations"):
        check(isinstance(record[field], list), f"Expected list for {field}")
    for issue in record["limitations"]:
        label(issue)
    if record["status"] == "blocked":
        check(record["limitations"], "Blocked record needs a reason")
    files = {filename(a) for a in record["assets"]}
    check(len(files) == len(record["assets"]), "Repeated asset")
    if "adjustment_sku" in record["physics"]:
        _check_preset(record)
    roles = {a["role"] for a in record["assets"]}
    if record["type"] == "kit" and record["status"] == "review":
        check(record["bom"] and "step" in roles and record["interfaces"], "Incomplete kit")
    if "drawing" in roles:
        check("step" in roles, "Drawing requires a model in this revision")
    for line in record["bom"]:
        keys(line, "id quantity")
        label(line["id"])
        check(type(line["quantity"]) is int and line["quantity"] > 0, "Invalid BOM quantity")
    deps = {line["id"] for line in record["bom"]}
    check(len(deps) == len(record["bom"]), "Combine repeated BOM lines")
    return deps


def index(document):
    keys(document, "format revision records")
    check(document["format"] == FORMAT, "Unsupported library format")
    label(document["revision"])
    rows = document["records"]
    check(isinstance(rows, list) and rows, "Expected at least one record")
    deps = {}
    for row in rows:
        links = validate(row)
        key = row["id"]
        check(key not in deps, f"Duplicate ID {key}")
        deps[key] = links
    for key, links in deps.items():
        check(
            links <= deps.keys(), f"Missing BOM references for {key}: {sorted(links - deps.keys())}"
        )
    tuple(TopologicalSorter(deps).static_order())
    return {row["id"]: row for row in rows}


def blockers(entries):
    """Propagate engineering holds up the BOM without modifying the source documents."""
    graph = {k: {a["id"] for a in r["bom"]} for k, r in entries.items()}
    result = {}
    for key in TopologicalSorter(graph).static_order():
        row = entries[key]
        held = row["status"] == "blocked" or row["interfaces"].get("motion", {}).get("hold") is True
        blocked = {key} if held else set()
        for child in graph[key]:
            blocked.update(result[child])
        result[key] = sorted(blocked)
    return result
