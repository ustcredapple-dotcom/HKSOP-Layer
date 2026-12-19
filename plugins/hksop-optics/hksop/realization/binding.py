"""Check registered optical slots against the actual kit BOM and evaluated wavelengths."""

from hksop.language import core
from hksop.library import catalog


def check(model, document, trace, index):
    for station in model["stations"]:
        kit = index[station["record"]]
        children = {line["id"] for line in kit["bom"]}
        slots = kit["physics"].get("opticalSlots", [])
        checks = station["catalog_checks"] = []
        for name in station["maps"]:
            node = document["maps"][name]
            kind = node["op"].removeprefix("bench_")
            if kind not in {"lens", "pbs"}:
                continue
            candidates = [
                s["replacesComponentId"]
                for s in slots
                if s.get("type") == kind and s.get("replacesComponentId")
            ]
            if len(candidates) != 1 or candidates[0] not in children:
                raise core.Unknown(f"Missing unique {kind} BOM link at {name}")
            part = index[candidates[0]]
            wavelength = trace["vectors"][node["in"][0]].get("lambda")
            fields = {}
            if kind == "lens":
                focal = node["params"]["focal"]
                if isinstance(focal, str) and focal.startswith("@"):
                    focal = document["factors"][focal[1:]]["value"]
                fields["focal_mm"] = focal
            audit = catalog.check_part(part["model"], kind, wavelength, **fields)
            audit.update(map=name, part_id=part["id"], revision=part["revision"], fields=fields)
            issues = ", ".join(audit["issues"])
            if part["brand"] != "LBTEK" or audit["state"] == "unknown":
                raise core.Unknown(f"Unverified optical slot at {name} ({part['model']}) {issues}")
            core.check(audit["state"] == "pass", f"{name} ({part['model']}) {issues}")
            checks.append(audit)
