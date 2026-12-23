"""Public application boundary. One operation registry for MCP, Python and CLI."""

from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from importlib.resources import files

from hksop.design import physical
from hksop.design.align import align
from hksop.design.document import Design
from hksop.design.search import search
from hksop.drawing import logic
from hksop.engine import coupling, joint, sizing
from hksop.engine.analysis import diagnose, solve_checked
from hksop.engine.pipeline import compile_case
from hksop.engine.point import evaluate
from hksop.engine.tuning import tune
from hksop.language import core
from hksop.library import adjustments, catalog, kits, models, supports
from hksop.realization import inventory


# Every port is declared once. The same contract is checked for non-MCP callers.
@dataclass(frozen=True, slots=True)
class Tool:
    about: str
    required: str
    optional: str
    handler: Callable[[dict], dict]

    def schema(self) -> dict:
        required = self.required.split()
        names = required + self.optional.split()
        return {
            "type": "object",
            "properties": {k: PARAMS[k] for k in names},
            "required": required,
            "additionalProperties": False,
        }

    def call(self, request: dict, *, frozen=None) -> dict:
        core.keys(request, self.required, self.optional)
        for key, value in request.items():
            spec = PARAMS[key]
            if value is None and "null" in spec["type"]:
                continue
            expected = spec["type"] if isinstance(spec["type"], str) else spec["type"][0]
            core.check(type(value) in TYPES[expected], f"{key} must be {expected}")
            if "enum" in spec:
                core.check(value in spec["enum"], f"unsupported {key}")
            if "items" in spec:
                core.check(
                    all(type(v) in TYPES[spec["items"]["type"]] for v in value),
                    f"invalid item in {key}",
                )
        if frozen is not None:
            return self.handler(request, frozen=frozen)
        return self.handler(request)


TYPES = {
    "object": (dict,),
    "number": (int, Fraction),
    "integer": (int,),
    "array": (list,),
    "string": (str,),
}


def field(kind, description, **kw):
    return dict(type=kind, description=description, **kw)


def array(kind, description):
    return field("array", description, items={"type": kind})


PARAMS = {
    "boards": field("object", "Board IDs, world origins, yaw angles and local hole grids."),
    "stations": field(
        "object", "All physical stations, including unresolved devices and return paths."
    ),
    "beams": array("object", "World-space segments from/to stations or named reference ports."),
    "ports": field("object", "Only reference ports without hardware, mapped to world XYZ mm."),
    "beam_radius_mm": field("number", "Positive radius for segments without a local envelope."),
    "adjustments": field(
        "object",
        "Station ID to axes, reserve, blocks, stock_only or live. All stations are checked automatically. Read wishes and mounts. Try example adjustable.",
    ),
    "port_heights_mm": field(
        "object", "Boundary port heights in the same board frame for spatial reflection."
    ),
    "placement": field(
        "object", "Board, optical datums, envelope, grid and actuation requirements."
    ),
    "modules": array(
        "object", "Native requests from Library.read. Step geometry requires separate verification."
    ),
    "coupling": field(
        "object",
        "Named exit offsets, observed installation IDs and per-head dx/dh/da/db tolerances.",
    ),
    "aperture": field(
        "object",
        "Local radius_mm or qRe/qIm (mm), incidence_deg, optional offset_mm and max_loss. Strict 1.5w margin.",
    ),
    "document": field("object", "HKSOP/0.7 graph. See example for a complete request."),
    "alignment": field(
        "object",
        "Matched Gaussian receiver, input box, axial corridor, observation order and minimum overlap.",
    ),
    "primitives": array(
        "object", "Unordered reusable bench_mirror and local_offset primitives, without slots."
    ),
    "requirements": field(
        "object",
        "Board and power requirements. Optional ratio_scan gives named relative powers by shot.",
    ),
    "models": array(
        "string", "Model IDs. Default bench@1. Also ray1@2, polarization@2 and gaussian@1."
    ),
    "catalogs": array("object", "Explicit HKSOP-Components/1 bindings from bind."),
    "standards": array("object", "HKSOP-Standard/1 policies added to C."),
    "tuning": field(
        "object",
        "HKSOP-Tuning/1. Optional ranges by component for joint coverage, hold intervals over the full RF sweep and stages with name, targets and optional tolerance. Use graph units.",
    ),
    "requests": field("object", "Named port.field ranges [lo,hi] in graph units; checked jointly."),
    "tolerances": field("object", "Symmetric error allowed per requested field after locking."),
    "targets": array("string", "Diagnostic rows, e.g. A.power. All constraints remain in force."),
    "rules": field(
        "object", "Map unresolved operation names to lists of replacement HKSOP/0.7 documents."
    ),
    "sku_order": array("string", "Prefer these SKUs in order, after mandatory filters."),
    "budget": field("integer", "Maximum search work."),
    "design": field("object", "HKSOP-Design/1 revision, including checksum."),
    "map_id": field("string", "Mapping to replace."),
    "subdocument": field("object", "Complete replacement graph with the same ordered boundary."),
    "bindings": field("object", "Explicit shared-factor or internal channel IDs."),
    "ids": array("string", "Sibling mapping IDs."),
    "values": field(
        "object",
        "Factor settings, kit_map input fields, joint request values or align observations.",
    ),
    "expected_rev": field("string", "Reject edits to an unexpected revision."),
    "rev": field("string", "Revision to restore from this design's history."),
    "name": field("string", "New map name or example identifier."),
    "kind": field(
        "string", "Catalog kind, e.g. mirror, mount, adjustment, lens, hwp, pbs, coupler or aom."
    ),
    "field": field("string", "Vector component, e.g. da, power, s1, freqShift."),
    "optics": field(
        "object",
        "Kit settings. Optional center_um, beam_radius_um, trim_urad, eta and reflectance.",
    ),
    "sku": field("string", "Exact catalog model."),
    "wavelength_nm": field(
        ["number", "null"], "Optical wavelength in nm. Null for a mechanical mount."
    ),
    "filters": field("object", "Exact catalog values or min_ and max_ bounds."),
    "maps": array("string", "Mappings sharing the same physical component."),
    "instance": field("string", "Unique hardware instance ID."),
    "axis": field("string", "Name of the mount control factor."),
    "turns": field("number", "Nominal turns of the mount screw."),
    "limit_urad": field("number", "Local mechanical half travel in µrad."),
    "board_mm": array("number", "Positive [width,height] in mm."),
    "nodes": array("object", "Part IDs, sizes and placement constraints."),
    "edges": array("object", "Directed routes with endpoint, direction and length limits."),
    "distances": array("object", "Pairwise separation requirements."),
    **{
        k + "_mm": field("number", s + " in mm.")
        for k, s in [
            ("step", "Sampling interval"),
            ("margin", "Board edge margin"),
            ("gap", "Mechanical gap"),
        ]
    },
}

# Operation effects are distinct from the numeric laws that implement them.
_EFFECTS = {
    "kit": ("da power s1 s2 s3", "kit"),
    "space": ("dx dh qRe", ""),
    "lens": ("da db qRe qIm", "lens"),
    "mirror": ("dx dh da db", "mirror"),
    "pbs": ("power s1 s2 s3", "pbs"),
    "qwp": ("s1 s2 s3", "qwp"),
    "hwp": ("s1 s2 s3", "hwp"),
    "dual": ("s1 s2 s3", "hwp qwp"),
    "aom_rf": ("power freqShift da db s1 s2 s3", "aom"),
    "aom": ("power freqShift s1 s2 s3", "aom"),
    "isolator": ("power s1 s2 s3", "isolator"),
    "coupler": ("power s1 s2 s3", "coupler"),
    "sampler": ("power s1 s2 s3", "sampler"),
    "split": ("dx da", ""),
    "q_space": ("qRe", ""),
    "identity": ("", ""),
}


def _query(r):
    result = []
    nm = r.get("wavelength_nm")
    for model in models.MODELS.values():
        for op in model.OPS:
            key = op.removeprefix("bench_")
            effects, kinds = _EFFECTS[key]
            if op == "hwp":
                effects = "phi"
            changes = [k for k in effects.split() if k in model.UNITS]
            if "field" in r and r["field"] not in changes:
                continue
            result.append(
                dict(
                    operation=op,
                    model=model.ID,
                    changes=changes,
                    kinds=kinds.split(),
                    candidates={"kit": [r["sku"] for r in kits.select({})]}
                    if key == "kit"
                    else {k: catalog.select(k, nm) for k in kinds.split()}
                    if nm is not None
                    else {},
                )
            )
    return {"operations": result}


def _parts(r):
    args = {k: v for k, v in r.items() if k not in ("filters", "aperture")}
    filters = r.get("filters", {})
    core.check(not filters.keys() & {"kind", "sku", "wavelength_nm"}, "reserved filter")
    if r["kind"] == "adjustment":
        core.check(
            r["wavelength_nm"] is None and "aperture" not in r,
            "Mechanical presets need a null wavelength and no aperture",
        )
        if "sku" in r:
            return adjustments.check_part(r["sku"], filters)
        rows = adjustments.select(filters)
        return dict(
            candidates=rows,
            matched=len(rows),
            scope="Review geometry only. Blocked assemblies cannot be placed.",
            manufacturing_released=False,
        )
    if r["kind"] == "support":
        core.check(
            r["wavelength_nm"] is None and "aperture" not in r,
            "Supports have no optical specification",
        )
        if "sku" in r:
            return supports.check_part(r["sku"], filters)
        rows = supports.select(filters)
        return dict(candidates=rows, matched=len(rows), scope="mechanical interfaces only")
    if r["kind"] == "kit":
        core.check("aperture" not in r, "Use kit_map for installed kit apertures")
        core.check(r["wavelength_nm"] is None, "Use null wavelength for mechanical kit poses")
        if "sku" in r:
            return kits.check_part(r["sku"], filters)
        rows = kits.select(filters)
        return dict(candidates=rows, matched=len(rows), scope="nominal kit poses only")
    if "sku" in r:
        result = catalog.check_part(**args, **filters)
        if "aperture" in r and result["state"] == "pass":
            report = sizing.select(
                [catalog.catalog()[args["sku"]]], r["aperture"], args["wavelength_nm"]
            )
            decision = (report["candidates"] + report["pending"] + report["rejected"])[0][
                "aperture"
            ]
            result.update(state=decision["state"], aperture=decision)
            if decision.get("reason"):
                result["issues"].append(decision["reason"])
        return result
    index = catalog.catalog()
    rows = [index[k] for k in catalog.select(**args, **filters)]
    if "aperture" in r:
        return sizing.select(rows, r["aperture"], r["wavelength_nm"])
    return {"candidates": rows, "matched": len(rows), "scope": "catalog only"}


def _bind(r):
    args = dict(r)
    kind = args.pop("kind")
    if kind == "kit":
        core.check(args.pop("wavelength_nm", None) is None, "Use null wavelength for kits")
        core.keys(args, "sku maps", "instance")
        return kits.bind(**args)
    if kind == "lens":
        core.keys(args, "sku maps wavelength_nm", "instance")
        return catalog.native_lens(**args)
    core.check(
        kind == "mount" and args.pop("wavelength_nm", None) is None,
        "use lens or mount with null wavelength",
    )
    return catalog.native_mount(**args)


def _kit_map(r):
    result = kits.kit_map(r)
    result["trace"] = evaluate(_compile(result["request"]))
    return result


def _compile(r):
    return compile_case(
        r["document"], r.get("models", ["bench@1"]), r.get("catalogs", []), r.get("standards", [])
    )


def _edit(action):
    def edit(r):
        design = Design.from_dict(r["design"])
        getattr(design, action)(**{k: v for k, v in r.items() if k != "design"})
        return design.as_dict()

    return edit


def _search(r):
    return search({k: v for k, v in r.items() if k != "budget"}, budget=r.get("budget", 128))


EXAMPLES = {
    "fiber": "propose",
    "steering": "search",
    "drift": "diagnose",
    "double_pass": "tune",
    "spot": "joint",
    "polarizer": "trace",
    "coupling": "align",
    "adjustable": "layout",
}


def _example(r):
    name = r["name"]
    core.check(name in EXAMPLES, "choose " + ", ".join(EXAMPLES))
    request = core.loads(
        files("hksop").joinpath("examples", name + ".json").read_text(encoding="utf-8")
    )
    return {"action": EXAMPLES[name], "request": request}


def _size(r):
    compiled = _compile(r)
    return sizing.graph(compiled, evaluate(compiled), r.get("filters", {}), r.get("sku_order", []))


ENV = "models catalogs standards"
TOOLS = {
    "schematic": Tool(
        "Draw an HKSOP document as a logical SVG before physical placement.",
        "document",
        "",
        lambda r: {"svg": logic.render(r["document"]), "manufacturing_released": False},
    ),
    "example": Tool(
        "Get an executable input by name: " + ", ".join(EXAMPLES) + ".", "name", "", _example
    ),
    "query": Tool(
        "Find optical operations by output component and wavelength.",
        "",
        "field wavelength_nm",
        _query,
    ),
    "piezo_target": Tool(
        "Get relative A/B/C contact displacements for OBJ-P3 from z_um, rx_deg and ry_deg in values.",
        "sku values",
        "",
        kits.piezo_target,
    ),
    "adjustment_map": Tool(
        "Find nominal coarse and fine settings, mounting holes, heights and mirror normals for review-only adjustments. Supply requirements.axis and absolute mechanical value (deg). Never releases a blocked assembly.",
        "sku requirements",
        "",
        adjustments.adjustment_map,
    ),
    "support_map": Tool(
        "Map mechanical mounting faces, active holes and spare positions. Use select kind support for IDs.",
        "sku",
        "instance values",
        supports.support_map,
    ),
    "kit_map": Tool(
        "Get a standard kit pose, a layout node and a ready-to-trace HKSOP/0.7 request. Use select kind kit for IDs.",
        "sku",
        "instance values optics",
        _kit_map,
    ),
    "select": Tool(
        "Find standard HKSOP assemblies (kind kit, support or adjustment, null wavelength) or LBTEK candidates. Verify physical fit.",
        "kind wavelength_nm",
        "filters aperture",
        _parts,
    ),
    "check_part": Tool(
        "Verify supplied SKU constraints and expose unverified proxies.",
        "sku kind wavelength_nm",
        "filters aperture",
        _parts,
    ),
    "bind": Tool(
        "Bind one lens, mount or kit pose to one or more optical mappings.",
        "kind sku maps",
        "wavelength_nm instance axis turns limit_urad",
        _bind,
    ),
    "validate": Tool(
        "Check graph topology, dimensions and constraints without requiring a realized topology.",
        "document",
        "",
        lambda r: {"order": core.validate(r["document"]), "scope": "syntax"},
    ),
    "compile": Tool(
        "Bind components, operators and standards into an explicit expression graph.",
        "document",
        ENV,
        _compile,
    ),
    "size_optics": Tool(
        "Size optical components for every visit to each station from incident q and map aperture conditions. Per-map filters are optional.",
        "document",
        ENV + " filters sku_order",
        _size,
    ),
    "trace": Tool(
        "Evaluate an optical graph at its current working point.",
        "document",
        ENV,
        lambda r: evaluate(_compile(r)),
    ),
    "solve": Tool(
        "Solve joint affine targets exactly including angular periods. Check current locked ranges.",
        "document",
        ENV,
        lambda r: solve_checked(_compile(r)),
    ),
    "tune": Tool(
        "Derive RF tunability on existing vector components. Check joint coverage, pointing stability and shared-hardware setpoints. Try example double_pass.",
        "document",
        ENV + " targets tuning",
        lambda r: tune(_compile(r), r.get("targets"), r.get("tuning")),
    ),
    "joint": Tool(
        "Check a box of named affine fields or ideal HWP/PBS tree powers. Return common controls. Try spot.",
        "document requests",
        ENV + " tolerances budget values",
        lambda r: joint.cover(
            _compile(r),
            r["requests"],
            r.get("tolerances", {}),
            r.get("budget", 256),
            r.get("values"),
        ),
    ),
    "diagnose": Tool(
        "Analyze degrees of freedom, attainable ranges, tolerance contributors and counterexamples.",
        "document",
        ENV + " targets",
        lambda r: diagnose(_compile(r), r.get("targets")),
    ),
    "create": Tool(
        "Start a revisioned design, including unresolved maps.",
        "document",
        "requirements",
        lambda r: Design(r["document"], r.get("requirements")).as_dict(),
    ),
    "replace": Tool(
        "Substitute a subgraph and invalidate stale results.",
        "design map_id subdocument",
        "bindings expected_rev",
        _edit("replace"),
    ),
    "merge": Tool(
        "Group sibling mappings under a named boundary.",
        "design ids name",
        "expected_rev",
        _edit("merge"),
    ),
    "set_factors": Tool(
        "Apply a candidate setting without changing any factor range.",
        "design values",
        "expected_rev",
        _edit("set_factors"),
    ),
    "rollback": Tool(
        "Restore a prior source revision and discard derived state.",
        "design rev",
        "expected_rev",
        _edit("rollback"),
    ),
    "assemble": Tool(
        "Reconcile all stations of a physical assembly before rendering. Include unbound and nonstandard devices. Local Creator returns held STEP models at original target stations.",
        "stations beams",
        "boards ports beam_radius_mm",
        inventory.assemble,
    ),
    "layout": Tool(
        "Check corridors and registered kit poses. All gaps go to local Creator automatically. Use assemble for the complete physical system. Blocked models stay pending. Try example adjustable. Enforce optional placement.stations.<id>.motorized (1 or 0) against actuation. Review mirror incidence_deg and optical limits separately.",
        "board_mm nodes edges",
        "gap_mm margin_mm step_mm budget distances placement adjustments port_heights_mm modules",
        physical.place,
    ),
    "module_layout": Tool(
        "Match a matrix or single unknown intent and place a module. Set placement.motorized=1 for required motorized recovery or scans. Otherwise unspecified requests try non-motorized modules first.",
        "document placement",
        "modules",
        physical.module,
    ),
    "coupling_audit": Tool(
        "Check all terminal fiber heads together. Count shared axes once. Include PBS T and R offsets, head placement and locking uncertainty.",
        "document",
        "coupling budget",
        coupling.audit,
    ),
    "propose": Tool(
        "Synthesize 2–32 passive fiber outputs. Optional ratio_scan replays named weights with fixed alignment. Report spatial and power independence separately.",
        "document requirements",
        "sku_order",
        physical.propose,
    ),
    "align": Tool(
        "Synthesize a continuous steering layout without slots. Check minimum count and a retuning policy. Try coupling.",
        "alignment primitives",
        "budget values",
        align,
    ),
    "search": Tool(
        "Recursively substitute agent-supplied mappings. Return tried alternatives and a verified witness if found.",
        "document rules",
        ENV + " requirements targets budget",
        _search,
    ),
}


def run(action: str, request: dict, *, frozen=None) -> dict:
    """Execute the same input as the CLI. Malformed data fails, missing proofs return unknown."""
    if action not in TOOLS:
        raise ValueError(f"unknown operation {action!r}")
    try:
        data = core.loads(core.dumps(request))
        result = TOOLS[action].call(data, frozen=frozen)
        if action in ("trace", "diagnose", "solve") and (
            check := coupling.screen(data["document"])
        ):
            result["coupling"] = check
        return result
    except core.Unknown as exc:
        return {"state": "unknown", "reason": str(exc), "manufacturing_released": False}
    except (
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        ArithmeticError,
        RecursionError,
    ) as exc:
        raise ValueError(f"{action}: invalid input ({exc})") from exc


def encode(value) -> str:
    """Exact JSON is the transport contract, including non-terminating fractions."""
    return core.dumps(value)


def decode(text):
    return core.loads(text)


def describe() -> list[dict]:
    return [
        dict(name=name, description=tool.about, inputSchema=tool.schema())
        for name, tool in TOOLS.items()
    ]
