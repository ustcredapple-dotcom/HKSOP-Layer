"""Account-scoped agent actions, kept out of the deterministic design/replay registry."""

import math
from collections.abc import Callable
from dataclasses import dataclass

from hksop import tools
from hksop.language import core
from hksop.library import adjustments, motion, post_grid, records, reflection
from hksop.preferences import interview, policy
from hksop.storage import library, profiles


def _recommend(r):
    selected = tools.run("select", {k: v for k, v in r.items() if k != "project"})
    profile = profiles.load()["profile"]
    context = {k: v for k, v in r.items() if k in ("project", "wavelength_nm") and v is not None}
    rows = [dict(row, id=row["sku"], features=["evidence"]) for row in selected["candidates"]]
    ranked = policy.rank(profile, rows, context)
    return {
        **selected,
        "candidates": ranked,
        **({"selected": ranked[0]["id"] if ranked else None} if "aperture" in r else {}),
        "sku_order": [v["id"] for v in ranked],
        "profile_revision": profile["revision"],
        "scope": "catalog filters then local preferences",
    }


def _components(r):
    root = library.attached()
    if root is None:
        return {
            "state": "unconfigured",
            "hint": "Use hksop attach-library DIR or configure HKSOP_LIBRARY.",
        }
    revision, index, priorities = library.read(root)
    blocked = records.blockers(index)
    if "id" in r:
        core.keys(r, "id")
        core.check(r["id"] in index, "Unknown record ID")
        row = index[r["id"]]
        return dict(
            revision=revision,
            record=row,
            blocked_by=blocked[row["id"]],
            priority=priorities.get(row["id"]),
            links=[
                {"id": a["id"], "quantity": a["quantity"], "name": index[a["id"]]["name"]}
                for a in row["bom"]
            ],
        )
    status = r.get("status", "review")
    purpose = r.get("purpose")
    if purpose:
        core.check("kind" in r, "Supply a matching kind to retain alternatives for a purpose")
    core.check(status in ("review", "reference", "blocked", "all"), "Invalid status")
    rows = []
    for key, row in index.items():
        effective = "blocked" if blocked[key] else row["status"]
        if status != "all" and effective != status:
            continue
        if any(row[k] != r[k] for k in ("type", "kind", "brand") if k in r):
            continue
        if "query" in r and not any(
            r["query"].casefold() in row[k].casefold() for k in ("id", "name", "model")
        ):
            continue
        pr = priorities.get(key, {})
        short = {
            f: row[f]
            for f in ("id", "name", "type", "kind", "brand", "model", "revision", "status")
        }
        rows.append(
            dict(
                short,
                status=effective,
                blocked_by=blocked[key],
                priority=pr,
                features=pr.get("features", []),
                assets=sorted({a["role"] for a in row["assets"]}),
            )
        )

    def order(row):
        p = row["priority"]
        return (
            (purpose not in p.get("purposes", [])),
            p.get("tier", 3),
            -p.get("designs", 0),
            -p.get("uses", 0),
            row["id"],
        )

    rows.sort(key=order)
    # Reference and blocked records can be inspected but are never recommended.
    if status == "review":
        profile = profiles.load()["profile"]
        context = {k: r[k] for k in ("project", "wavelength_nm") if k in r}
        rows = policy.rank(profile, rows, context)
    return {
        "revision": revision,
        "matched": len(rows),
        "entries": rows,
        "manufacturing_released": False,
        "scope": "mechanical inventory only; verify optical, interface and fit constraints separately",
    }


def _adjustment(r):
    target = r["requirements"]
    core.check(
        target.get("axis") in ("yaw", "pitch", "translation") and "value" in target,
        "Specify one motion axis and a value",
    )
    root = library.attached()
    if root is None:
        # Offline inspection remains possible without presenting a real inventory.
        previews = [
            tools.run("adjustment_map", dict(sku=row["sku"], requirements=target))
            for row in adjustments.select({"axis": target["axis"]})
        ]
        return dict(
            state="unconfigured", candidates=[], withheld=previews, manufacturing_released=False
        )
    revision, index, _ = library.read(root)
    blocked = records.blockers(index)
    candidates, withheld = [], []
    for row in index.values():
        spec = row["interfaces"].get("motion")
        if not spec or spec.get("axis") != target["axis"]:
            continue
        if "adjustment_sku" in row["physics"]:
            # These records carry a verified static pose and a separate mounting table.
            # A match in the table does not remove the engineering hold.
            preview = tools.run(
                "adjustment_map", dict(sku=row["physics"]["adjustment_sku"], requirements=target)
            )
            withheld.append(
                dict(
                    preview,
                    id=row["id"],
                    name=row["name"],
                    revision=row["revision"],
                    motion=spec,
                    blocked_by=blocked[row["id"]],
                    limitations=row["limitations"],
                )
            )
            continue
        test = motion.evaluate(
            spec,
            {k: v for k, v in target.items() if k not in ("adapter_face_mm", "post_clock_deg")},
        )
        if "adapter_face_mm" in target or "post_clock_deg" in target:
            if test["state"] == "candidate":
                test["state"] = "unknown"
            test["reasons"].append("No registered face or post clock mapping")
        if row["status"] != "review" or blocked[row["id"]]:
            test["state"] = "blocked"
            test["reasons"].append("Record excluded from recommendations")
        entry = dict(
            id=row["id"],
            name=row["name"],
            revision=row["revision"],
            motion=spec,
            blocked_by=blocked[row["id"]],
            limitations=row["limitations"],
            **test,
        )
        if test["state"] == "candidate":
            if spec["mode"] == "indexed" and "settings" in spec:
                setting = spec["settings"].get(str(target["value"]))
                if setting is not None:
                    entry["setting"] = setting
            candidates.append(entry)
        else:
            withheld.append(entry)
    return dict(
        revision=revision,
        candidates=candidates,
        withheld=withheld,
        state="candidate" if candidates else "unknown",
        scope="Mechanical preset only. Verify loaded height, datum, clearance and locking.",
        manufacturing_released=False,
    )


def _place_mirror(r):
    c = r["C"]
    core.keys(
        c,
        "board_mm pitch_mm edge_to_first_hole_mm",
        "thread mount post_width_mm min_body_edge_mm occupied_holes_mm allowed_base_yaw_deg "
        "translational_axis allow_reindex allow_reverse mandatory_continuous_axes live "
        "base top height_mm stack_mm accuracy nominal_axis_mm allowed_height_deviation_mm "
        "min_height_mm angular_tol_deg port_tol_mm center_tol_mm frame other_axes preset "
        "medium_index power_model radial_guard_mm gaussian_multiplier beam_radius_mm diameter_mm",
    )
    optics = reflection.solve(r["Vin"], r["Vout"], c)
    result = dict(
        state="unknown",
        optics=optics,
        selected=None,
        trials=[],
        scope="Single horizontal reflection, centered carrier, square M6 post grid. Post width defaults to 35 mm. Verify installed height, full envelopes, clearance, apertures and locking separately.",
        unverified_fields=sorted(
            c.keys()
            & {
                "frame",
                "other_axes",
                "preset",
                "medium_index",
                "power_model",
                "radial_guard_mm",
                "gaussian_multiplier",
            }
        ),
        manufacturing_released=False,
    )
    if optics["state"] != "candidate":
        return result
    root = library.attached()
    if root is None:
        return dict(result, state="unconfigured")
    revision, index, _ = library.read(root)
    result["revision"] = revision
    blocked = records.blockers(index)
    limits = {
        k: c[k] for k in ("live", "base", "top", "stack_mm", "height_mm", "accuracy") if k in c
    }
    for key, row in sorted(index.items()):
        spec = row["interfaces"].get("motion", {})
        if spec.get("axis") != "translation" or spec.get("mount") != "post":
            continue
        if blocked[key] or row["status"] != "review" or spec.get("hold"):
            result["trials"].append(
                dict(id=key, state="blocked", reasons=["Record excluded from recommendations"])
            )
            continue
        grid = library.grid_evidence(root, row)
        if not grid:
            result["trials"].append(
                dict(id=key, state="unknown", reasons=["No verified post grid data"])
            )
            continue
        for pose in post_grid.poses(optics["point_mm"], optics["normal_az_deg"], c, grid):
            test = motion.evaluate(
                spec,
                dict(
                    axis="translation",
                    value=pose["reading_mm"],
                    mode="continuous",
                    mount="post",
                    **limits,
                ),
            )
            pose["reasons"].extend(test["reasons"])
            state = (
                "incompatible"
                if pose["reasons"] and test["state"] == "candidate"
                else test["state"]
            )
            result["trials"].append(
                dict(
                    id=key,
                    revision=row["revision"],
                    state=state,
                    **pose,
                    evidence_sha256=grid["evidence_sha256"],
                    orientation_sha256=grid["orientation_sha256"],
                    bases=spec.get("bases"),
                    top=spec.get("top"),
                    limitations=row["limitations"],
                )
            )
    feasible = [p for p in result["trials"] if p["state"] == "candidate"]
    if feasible:
        result["selected"] = min(
            feasible, key=lambda p: (p["reading_mm"], p["orientation"] == "reverse", p["id"])
        )
        result["state"] = "candidate"
    return result


@dataclass(frozen=True)
class Action:
    description: str
    required: str
    optional: str
    fn: Callable[[dict], dict]

    def call(self, args):
        core.keys(args, self.required, self.optional)
        for k, v in args.items():
            kind = FIELDS[k]["type"]
            if isinstance(kind, list) and v is None:
                continue
            name = kind[0] if isinstance(kind, list) else kind
            if name == "boolean":
                core.check(type(v) is bool, "Expected boolean")
            else:
                core.check(type(v) in tools.TYPES[name], f"Expected {name} for {k}")
        return self.fn(args)


FIELDS = {
    **tools.PARAMS,
    "Vin": tools.field(
        "object", "Input reference point p_mm and unit propagation vector dir, both XYZ."
    ),
    "Vout": tools.field(
        "object", "Output reference point p_mm and outgoing unit propagation vector dir, both XYZ."
    ),
    "C": tools.field(
        "object",
        "board_mm, pitch_mm and edge_to_first_hole_mm. Optional occupied_holes_mm, allowed_base_yaw_deg, translational_axis, allow_reindex, allow_reverse and tolerances.",
    ),
    "title": tools.field("string", "Optional request title."),
    "conversation_id": tools.field(
        "string",
        "Stable opaque ID of the current conversation. Reuse it within the same conversation.",
    ),
    "form_id": tools.field(
        "string", "Unique ID for this answer or correction. Retry unchanged with the same ID."
    ),
    "expected_revision": tools.field("integer", "Revision returned by interview."),
    "finish": tools.field("boolean", "End onboarding now, including if the user declines it."),
    "items": tools.field(
        "array",
        "Only structured answers from this conversation.",
        items={
            "type": "object",
            "required": ["target", "evidence"],
            "additionalProperties": False,
            "properties": {
                "target": tools.field(
                    "object",
                    "One of id, brand, kind or feature (cost, stock, compact, stability, adjustability, reuse, evidence).",
                ),
                "scope": tools.field(
                    "object", "Optional project, wavelength_nm, brand, id or kind."
                ),
                "priority": tools.field(
                    "integer", "1 to 100, higher first.", minimum=1, maximum=100
                ),
                "action": tools.field(
                    "string", "Change this scoped decision.", enum=["prefer", "avoid", "remove"]
                ),
                "evidence": tools.field(
                    "string",
                    "Explicit long-term, one-off or requires confirmation.",
                    enum=["explicit", "once", "inferred"],
                ),
            },
        },
    ),
    "project": tools.field("string", "Optional project label for scoped preferences."),
    "type": tools.field("string", "Record type: kit, part or tool.", enum=["kit", "part", "tool"]),
    "brand": tools.field("string", "Exact manufacturer."),
    "status": tools.field(
        "string",
        "Default review. Reference and blocked are for inspection only.",
        enum=["review", "reference", "blocked", "all"],
    ),
    "purpose": tools.field(
        "string", "Prefer a documented use case within a kind. Alternatives remain visible."
    ),
    "query": tools.field("string", "Substring of ID, name or model."),
    "id": tools.field(
        "string", "Local record ID for components, optional request label for place_mirror."
    ),
}
ACTIONS = {
    "interview": Action(
        "Start each design conversation here. Ask the optional questions in the user's language and check for changes.",
        "",
        "conversation_id",
        lambda r: interview.plan(profiles.load(), **r),
    ),
    "feedback": Action(
        "Write current structured answers or corrections to the private profile. Never submit transcripts or guessed permanent decisions.",
        "conversation_id form_id items expected_revision",
        "finish",
        lambda r: profiles.save(**r),
    ),
    "recommend": Action(
        "Filter optical candidates, then rank by profile. Pass sku_order to propose to freeze an order.",
        "kind wavelength_nm",
        "filters project aperture",
        _recommend,
    ),
    "place_mirror": Action(
        "Solve one horizontal turn from port vectors. Search adjacent post holes and verified reversed mounts automatically, preserving mirror orientation. No preset value required.",
        "Vin Vout C",
        "id title",
        _place_mirror,
    ),
    "adjustment": Action(
        "For port vectors and a post grid use place_mirror. Screen mechanical presets. Review-only mappings appear under withheld. Optional adapter_face_mm and post_clock_deg constrain registered presets. requirements: axis yaw/pitch (deg) or translation (mm), value, optional mode, mount, live, base, top, height_mm, stack_mm, accuracy.",
        "requirements",
        "",
        _adjustment,
    ),
    "components": Action(
        "Inspect attached mechanical library, CAD, interfaces and BOM. Excludes blocked items by default. Wavelength scopes preferences only.",
        "",
        "id query type kind brand status purpose project wavelength_nm",
        _components,
    ),
}


def describe():
    return [
        dict(
            name=name,
            description=a.description,
            inputSchema={
                "type": "object",
                "additionalProperties": False,
                "required": a.required.split(),
                "properties": {k: FIELDS[k] for k in (a.required + " " + a.optional).split()},
            },
        )
        for name, a in ACTIONS.items()
    ]


def _station_request(action, request, result):
    """Turn an exhausted single-station search into an ordinary assembly request."""
    key = request.get("id") or ("mirror" if action == "place_mirror" else "preset")
    station = dict(kind="preset", intent=request, reason="No eligible standard mechanism")
    data = dict(stations={key: station}, beams=[])
    if action != "place_mirror":
        return data
    station["kind"] = "mirror"
    c = request["C"]
    if len(c["board_mm"]) != 3:
        return data
    p, u = request["Vin"]["p_mm"], request["Vin"]["dir"]
    q, v = request["Vout"]["p_mm"], request["Vout"]["dir"]
    dot = sum(float(x) * float(y) for x, y in zip(u, v, strict=True))
    # Solve p+t*u=q-s*v. Skew, parallel and behind-port intersections
    # are incomplete engineering demands, never inferred mirror locations.
    if abs(dot) >= 1 - 1e-12:
        return data
    delta = [float(b - a) for a, b in zip(p, q, strict=True)]
    a, b = [sum(float(x) * y for x, y in zip(axis, delta, strict=True)) for axis in (u, v)]
    t, s = (a - dot * b) / (1 - dot * dot), (b - dot * a) / (1 - dot * dot)
    pt = [float(x) + t * float(y) for x, y in zip(p, u, strict=True)]
    if (
        min(t, s) <= 0
        or math.dist(pt, [float(x) - s * float(y) for x, y in zip(q, v, strict=True)]) > 1e-6
    ):
        return data
    if c.get("thread", "M6") != "M6":
        return data
    origin = c["edge_to_first_hole_mm"]
    if isinstance(origin, list):
        return data
    if any(
        abs(
            (float(span) - 2 * float(origin)) / float(c["pitch_mm"])
            - round((float(span) - 2 * float(origin)) / float(c["pitch_mm"]))
        )
        > 1e-8
        for span in c["board_mm"][:2]
    ):
        return data
    station.update(center_mm=pt, board="Board", motorized=int(bool(c.get("live"))))
    if "diameter_mm" in c:
        station["diameter_mm"] = c["diameter_mm"]
    first, last = key + "_I", key + "_O"
    return dict(
        data,
        boards={
            "Board": dict(
                size_mm=c["board_mm"],
                pitch_mm=c["pitch_mm"],
                origin_mm=[origin, origin],
                hole_diameter_mm=6,
                occupied_holes_mm=c.get("occupied_holes_mm", []),
            )
        },
        ports={first: p, last: q},
        beam_radius_mm=c.get("beam_radius_mm", 0),
        beams=[{"from": first, "to": key}, {"from": key, "to": last}],
    )


def dispatch(action, request):
    if action not in ACTIONS:
        return tools.run(action, request)
    try:
        result = ACTIONS[action].call(request)
        if action in ("place_mirror", "adjustment") and result["state"] != "candidate":
            req = _station_request(action, request, result)
            assembly = tools.run("assemble", req)
            result.update(handoff=assembly["handoff"], assembly=assembly, assembly_request=req)
        return result
    except OSError as exc:
        raise ValueError(f"Local storage unavailable ({type(exc).__name__})") from exc
    except (
        KeyError,
        TypeError,
        AttributeError,
        IndexError,
        ArithmeticError,
        RecursionError,
    ) as exc:
        raise ValueError(f"Invalid {action} input or stored data") from exc
