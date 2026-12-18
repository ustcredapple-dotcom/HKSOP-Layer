"""Account-scoped agent actions, kept out of the deterministic design/replay registry."""

from collections.abc import Callable
from dataclasses import dataclass

from hksop import tools
from hksop.language import core
from hksop.library import motion, records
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
        return {"state": "unconfigured", "manufacturing_released": False}
    revision, index, _ = library.read(root)
    blocked = records.blockers(index)
    candidates, withheld = [], []
    for row in index.values():
        spec = row["interfaces"].get("motion")
        if not spec or spec.get("axis") != target["axis"]:
            continue
        test = motion.evaluate(spec, target)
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
    "id": tools.field("string", "Return one complete local record; omit all other fields."),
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
        "filters project",
        _recommend,
    ),
    "adjustment": Action(
        "Screen mechanical presets, not optical deflection. requirements: axis yaw/pitch (deg) or translation (mm), value, optional mode, mount, live, base, top, height_mm, stack_mm, accuracy.",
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


def dispatch(action, request):
    if action not in ACTIONS:
        return tools.run(action, request)
    try:
        return ACTIONS[action].call(request)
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
