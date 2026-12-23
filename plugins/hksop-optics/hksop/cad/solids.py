"""Optional Open CASCADE geometry in mm. No hardware is synthesized from footprints.

The board models the declared cylindrical holes, not helical threads. Verification
is static and applies to the supplied closed solids and finite beam cylinders.
"""

import math
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import combinations, product
from numbers import Real
from pathlib import Path
from urllib.parse import quote, unquote

from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_Copy,
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakePolygon,
    BRepBuilderAPI_MakeWire,
)
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane
from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.Message import Message, Message_PrinterOStream
from OCP.Standard import Standard_Failure
from OCP.STEPCAFControl import STEPCAFControl_Reader, STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader
from OCP.TCollection import TCollection_ExtendedString as Text
from OCP.TDataStd import TDataStd_Name as Name
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location as Location
from OCP.TopoDS import TopoDS, TopoDS_Compound
from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool

try:
    from OCP.collections import List_TopoDS_Shape as ShapeList
    from OCP.collections import Sequence_TDF_Label as Labels
except ImportError:  # Open CASCADE 7
    from OCP.TDF import TDF_LabelSequence as Labels
    from OCP.TopTools import TopTools_ListOfShape as ShapeList

_IO_LOCK = threading.RLock()
_LINEAR_MM = 1e-4
_VOLUME_MM3 = 1e-6
_BEAM_MM = 1e-6
_MAX_HOLES = 10_000
_MAX_PAIRS = 2_000_000
_MAX_EXACT = 20_000


@contextmanager
def kernel():
    """Contain native failures at the optional CAD boundary."""
    try:
        yield
    except Standard_Failure as exc:
        raise RuntimeError("Open CASCADE could not resolve the geometry") from exc


@contextmanager
def _step_io():
    # STEP transfer writes native progress messages to stdout by default. An
    # MCP/CLI stream must contain only its own messages. Restore all printers.
    with _IO_LOCK:
        messenger = Message.DefaultMessenger_s()
        console = [p for p in messenger.Printers() if isinstance(p, Message_PrinterOStream)]
        try:
            for p in console:
                messenger.RemovePrinter(p)
            yield
        finally:
            for p in console:
                messenger.AddPrinter(p)


def _vector(values, n):
    if len(values) != n or any(
        isinstance(v, bool) or not isinstance(v, Real) or not math.isfinite(v) for v in values
    ):
        raise ValueError(f"Expected {n} finite coordinates")
    return tuple(map(float, values))


def _placement(matrix):
    if len(matrix) != 4:
        raise ValueError("Expected a homogeneous 4x4 matrix")
    rows = [_vector(row, 4) for row in matrix]
    if rows[3] != (0, 0, 0, 1):
        raise ValueError("Invalid homogeneous row")
    a, b, c = [gp_Vec(*row[:3]) for row in rows[:3]]
    if max(abs(v.Magnitude() - 1) for v in (a, b, c)) > 1e-9 or (
        abs(a.Dot(b)) > 1e-9 or (a.Crossed(b) - c).Magnitude() > 1e-9
    ):
        raise ValueError("Expected a proper rigid placement without scale, shear or reflection")
    t = gp_Trsf()
    t.SetValues(*(value for row in rows[:3] for value in row))
    return Location(t)


def _closed(shape):
    # A per-solid selection must never silently discard a separate open shell.
    return (
        TopExp_Explorer(shape, TopAbs_SOLID).More()
        and not TopExp_Explorer(shape, TopAbs_FACE, TopAbs_SOLID).More()
        and all(BRep_Tool.IsClosed_s(s) for s in _parts(shape, TopAbs_SHELL))
    )


def load_projection(path: Path, matrix):
    """Load every transfer root; compose world placement with existing locations."""
    loc = _placement(matrix)
    if not path.is_file():
        raise FileNotFoundError(path)
    with _step_io():
        reader = STEPControl_Reader()
        if reader.ReadFile(str(path)) != IFSelect_RetDone:
            raise ValueError("Cannot parse STEP")
        reader.SetSystemLengthUnit(1.0)
        roots = reader.NbRootsForTransfer()
        if not roots or reader.TransferRoots() != roots:
            raise ValueError("Incomplete STEP root transfer")
        shape = reader.OneShape()
    if shape.IsNull() or not TopExp_Explorer(shape, TopAbs_FACE).More():
        raise ValueError("STEP contains no surfaces")
    return shape.Moved(loc), _closed(shape)


def load_step(path: Path, matrix):
    """Only return complete solids for analysis and assembly."""
    shape, closed = load_projection(path, matrix)
    if not closed:
        raise RuntimeError("Incomplete STEP: non-solid faces or open shells")
    return shape


def transform(shape, matrix):
    """Left-compose a rigid world placement with the existing location."""
    return shape.Moved(_placement(matrix))


def compound(shapes: list):
    """Keep all constituent solids and their locations without fusing them."""
    if not shapes:
        raise ValueError("Cannot assemble an empty compound")
    result = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(result)
    for shape in shapes:
        if shape.IsNull():
            raise ValueError("Cannot add a null shape")
        builder.Add(result, shape)
    return result


def board(spec):
    """Extrude the perforated top face down from z=0, on a symmetric grid."""
    w, h, thickness = _vector(spec["size_mm"], 3)
    x0, y0 = _vector(spec["origin_mm"], 2)
    pitch, diameter = _vector((spec["pitch_mm"], spec["hole_diameter_mm"]), 2)
    if min(w, h, thickness, diameter) <= 0 or min(2 * x0, 2 * y0, pitch) <= diameter:
        raise ValueError("Holes must be disjoint and strictly inside the board")

    def count(size, margin):
        steps = (size - 2 * margin) / pitch
        if not math.isfinite(steps) or steps < 0 or abs(steps - round(steps)) > 1e-8:
            raise ValueError("Pitch and board size do not give equal edge margins")
        return round(steps) + 1

    nx, ny = count(w, x0), count(h, y0)
    if nx * ny > _MAX_HOLES:
        raise ValueError("Too many holes for a single board")
    rim = BRepBuilderAPI_MakePolygon()
    for x, y in ((0, 0), (w, 0), (w, h), (0, h)):
        rim.Add(gp_Pnt(x, y, 0))
    rim.Close()
    face = BRepBuilderAPI_MakeFace(rim.Wire())
    down = gp_Dir(0, 0, -1)
    for i, j in product(range(nx), range(ny)):
        center = gp_Pnt(x0 + pitch * i, y0 + pitch * j, 0)
        circle = gp_Circ(gp_Ax2(center, down), diameter / 2)
        face.Add(BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(circle).Edge()).Wire())
    return BRepPrimAPI_MakePrism(face.Face(), gp_Vec(0, 0, -thickness)).Shape()


def _parts(shape, kind):
    it = TopExp_Explorer(shape, kind)
    while it.More():
        yield it.Current()
        it.Next()


def triangles(shape, *, singular=None, dense_grid=False, outline=None):
    """Tessellate for display. Default to strict complete face coverage.

    An occurrence review may supply an explicit omission register. Only faces
    of zero integrated area qualify. A reference frame may instead supply
    an outline handler for failed faces. Never change the underlying B-rep.
    """
    if dense_grid:
        # Delaunay meshing of a single planar face with thousands of holes
        # can dominate peak memory. Use a separate display tolerance here.
        from OCP import IMeshTools

        params = IMeshTools.IMeshTools_Parameters()
        params.Deflection = 0.25
        params.Angle = 0.75
        params.InParallel = False
        params.MeshAlgo = IMeshTools.IMeshTools_MeshAlgoType_Delabella
        mesh = BRepMesh_IncrementalMesh(shape, params)
    else:
        mesh = BRepMesh_IncrementalMesh(shape, 0.08, False, 0.35, True)
    if not mesh.IsDone():
        raise ValueError("Tessellation failed")
    cast = getattr(TopoDS, "Face", None) or TopoDS.Face_s
    result = []
    for index, item in enumerate(_parts(shape, TopAbs_FACE)):
        face, loc = cast(item), Location()
        m = BRep_Tool.Triangulation_s(face, loc)
        if m is None or not m.NbTriangles():
            if singular is not None:
                surface = GProp_GProps()
                BRepGProp.SurfaceProperties_s(face, surface)
                if surface.Mass() == 0.0:
                    singular.append(dict(face=index, area_mm2=0, bounds_mm=_bounds(face)))
                    continue
            if outline is not None:
                outline(index, face)
                continue
            raise ValueError("Face has no display mesh")
        t = loc.Transformation()
        vertices = [list(m.Node(j + 1).Transformed(t).Coord()) for j in range(m.NbNodes())]
        for j in range(1, m.NbTriangles() + 1):
            a, b, c = m.Triangle(j).Get()
            if face.Orientation() == TopAbs_REVERSED:
                b, c = c, b
            result.append([vertices[a - 1], vertices[b - 1], vertices[c - 1]])
    if not result:
        raise ValueError("No triangles in shape")
    return result


def _outlines(face):

    lines = []
    for edge in _parts(face, TopAbs_EDGE):
        cast = getattr(TopoDS, "Edge", None) or TopoDS.Edge_s
        curve = BRepAdaptor_Curve(cast(edge))
        a, b = curve.FirstParameter(), curve.LastParameter()
        points = [curve.Value(a + (b - a) * i / 32).Coord() for i in range(33)]
        lines.append([[round(v, 6) for v in point] for point in points])
    return lines


def reference_mesh(body, dense):
    """Keep incomplete reference faces visible as edges. No geometric repairs."""
    singular = []
    failed = []

    def outline(index, face):
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props)
        failed.append(
            dict(
                face=index,
                bounds_mm=_bounds(face),
                signed_area_mm2=props.Mass(),
                outlines=_outlines(face),
            )
        )

    mesh = triangles(body, singular=singular, dense_grid=dense, outline=outline)
    return mesh, dict(unmeshed_zero_area=singular, failed_faces=failed)


def _document():
    doc = TDocStd_Document(Text("MDTV-XCAF"))
    return doc, XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())


def _require(valid, message):
    if not valid:
        raise ValueError(message)


def occurrences(path):
    """Yield named leaf occurrences with every nested placement composed."""
    from OCP.TDF import TDF_Label

    tool = XCAFDoc_ShapeTool
    doc, tree = _document()
    with _step_io():
        reader = STEPCAFControl_Reader()
        reader.SetNameMode(True)
        _require(
            reader.ReadFile(str(path)) == IFSelect_RetDone and reader.Transfer(doc),
            "Cannot read the supplied assembly",
        )
    roots = Labels()
    tree.GetFreeShapes(roots)

    def label(n):
        name = Name()
        return name.Get().ToExtString() if n.FindAttribute(Name.GetID_s(), name) else ""

    def visit(n, transform, prefix, via="", level=0):
        _require(level < 64, "Excessive STEP assembly nesting")
        if tool.IsReference_s(n):
            part = TDF_Label()
            _require(tool.GetReferredShape_s(n, part), "Broken STEP reference")
            yield from visit(
                part, transform.Multiplied(tool.GetLocation_s(n)), prefix, label(n), level + 1
            )
            return
        path = [*prefix, [via, label(n)]]
        if tool.IsAssembly_s(n):
            members = Labels()
            _require(tool.GetComponents_s(n, members) and members.Length(), "Empty subassembly")
            for i in range(1, members.Length() + 1):
                yield from visit(members.Value(i), transform, path, level=level + 1)
        else:
            shape = tool.GetShape_s(n).Moved(transform)
            _require(not shape.IsNull(), "Null fixture geometry")
            yield path, shape

    for i in range(1, roots.Length() + 1):
        yield from visit(roots.Value(i), Location(), [])


def export(shapes: dict, path: Path) -> None:
    """Write one named occurrence per instance, keeping actual B-rep geometry."""
    if not shapes or any(not isinstance(k, str) or not k for k in shapes):
        raise ValueError("Expected nonempty STEP instance names")
    doc, tool = _document()
    root = tool.NewShape()
    Name.Set_s(root, Text("HKSOP"))
    seen = set()
    for key, shape in shapes.items():
        if shape.IsNull():
            raise ValueError("Null shape: " + key)
        # STEP writers differ in support for non-ASCII and reserved characters.
        # Coincident occurrences sharing a TShape may otherwise lose their IDs.
        token = hash(shape)
        if token in seen:
            shape = BRepBuilderAPI_Copy(shape, False, False).Shape()
        seen.add(token)
        name = Text(quote(key, safe="._-"))
        definition = tool.NewShape()
        tool.SetShape(definition, shape.Located(Location()))
        Name.Set_s(definition, name)
        occurrence = tool.AddComponent(root, definition, shape.Location())
        Name.Set_s(occurrence, name)
    tool.UpdateAssemblies()
    with _step_io():
        writer = STEPCAFControl_Writer()
        writer.SetNameMode(True)
        if (
            not writer.Transfer(doc, STEPControl_AsIs)
            or writer.Write(str(path)) != IFSelect_RetDone
        ):
            raise ValueError("STEP assembly export failed")


def _readback(path):
    doc, tool = _document()
    with _step_io():
        reader = STEPCAFControl_Reader()
        reader.SetNameMode(True)
        if reader.ReadFile(str(path)) != IFSelect_RetDone or not reader.Transfer(doc):
            raise ValueError("Assembly STEP readback failed")
    roots, items = Labels(), Labels()
    tool.GetFreeShapes(roots)
    if roots.Length() != 1 or not XCAFDoc_ShapeTool.GetComponents_s(roots.Value(1), items):
        raise ValueError("Expected one STEP assembly")
    result = {}
    for i in range(1, items.Length() + 1):
        item, attr = items.Value(i), Name()
        if not item.FindAttribute(Name.GetID_s(), attr):
            raise ValueError("Unnamed STEP instance")
        key = unquote(attr.Get().ToExtString())
        if not key or key in result:
            raise ValueError("Missing or duplicate STEP instance")
        result[key] = XCAFDoc_ShapeTool.GetShape_s(item)
    return result


def assembly_parts(path, *, allow_groups=False):
    """Read named solid occurrences. Reject duplicate labels and open shells."""
    parts = _readback(path)
    if not parts or any(
        not _closed(s) or not members(s) or (not allow_groups and len(members(s)) != 1)
        for s in parts.values()
    ):
        raise ValueError("Expected one closed solid per named part")
    return parts


def disk_faces(shape, radius):
    """Centre and outward unit normal of each full circular end plane of a blank."""
    cast = getattr(TopoDS, "Face", None) or TopoDS.Face_s
    result = []
    for item in _parts(shape, TopAbs_FACE):
        face = cast(item)
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() != GeomAbs_Plane:
            continue
        properties = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, properties)
        if abs(properties.Mass() - math.pi * radius**2) > 1e-5:
            continue
        normal = surface.Plane().Axis().Direction().Coord()
        if face.Orientation() == TopAbs_REVERSED:
            normal = tuple(-u for u in normal)
        result.append((list(properties.CentreOfMass().Coord()), list(normal)))
    return result


def members(shape):
    """Solid occurrences, without deduplication or spatial sorting."""
    return list(_parts(shape, TopAbs_SOLID))


def _bounds(shape):
    b = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, b, False, False)
    if b.IsVoid() or b.IsOpen():
        raise ValueError("Unbounded or empty geometry")
    return _vector(b.CornerMin().Coord() + b.CornerMax().Coord(), 6)


def mounting_holes(shape, *, base=0):
    """Full cylindrical holes beginning at z=base, including a connected entry chamfer.

    Return the radius of the bore, not the larger chamfer radius. A slot or
    external boss with a circular arc must not count as a mounting hole.
    """
    face_cast = getattr(TopoDS, "Face", None) or TopoDS.Face_s
    edge_cast = getattr(TopoDS, "Edge", None) or TopoDS.Edge_s
    chamfers, rims = set(), {}
    for f in _parts(shape, TopAbs_FACE):
        surface = BRepAdaptor_Surface(face_cast(f))
        kind = surface.GetType()
        if kind not in (GeomAbs_Cylinder, GeomAbs_Cone):
            continue
        geom = surface.Cylinder() if kind == GeomAbs_Cylinder else surface.Cone()
        if (f.Orientation() == TopAbs_REVERSED) != geom.Position().Direct():
            continue
        if abs(geom.Axis().Direction().Z()) < 1 - 1e-10:
            continue
        lo, hi = (u - base for u in _bounds(f)[2::3])
        if lo < -_LINEAR_MM or hi <= _LINEAR_MM:
            continue
        for edge in _parts(f, TopAbs_EDGE):
            curve = BRepAdaptor_Curve(edge_cast(edge))
            if curve.GetType() != GeomAbs_Circle:
                continue
            circle = curve.Circle()
            x, y, z = circle.Location().Coord()
            z -= base
            if kind == GeomAbs_Cone:
                if abs(lo) <= _LINEAR_MM and abs(z - hi) <= _LINEAR_MM:
                    chamfers.add(hash(edge))
            elif abs(z - lo) <= _LINEAR_MM and abs(circle.Radius() - geom.Radius()) <= _LINEAR_MM:
                key = (round(x, 6), round(y, 6), round(geom.Radius(), 6))
                arc = curve.LastParameter() - curve.FirstParameter()
                rims.setdefault(key, []).append((hash(edge), z, arc))
    result = []
    for key, edges in rims.items():
        span = sum(arc for edge, z, arc in edges if abs(z) <= _LINEAR_MM or edge in chamfers)
        if span >= math.tau - 1e-6:
            result.append(key)
    return sorted(result)


def _properties(shape):
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    mass = props.Mass()
    if not math.isfinite(mass):
        raise ValueError("Nonfinite solid volume")
    return props


def _measure(solids):
    total = GProp_GProps()
    for s in solids:
        props = _properties(s)
        if props.Mass() <= 0:
            raise ValueError("Nonpositive volume in a solid")
        total.Add(props)
    center = _vector(total.CentreOfMass().Coord(), 3) if solids else (0, 0, 0)
    return total.Mass(), list(center)


@dataclass
class _Body:
    name: str
    index: int
    solid: object
    box: tuple


def _inspect(name, shape):
    solids = members(shape)
    closed = _closed(shape)
    valid = BRepCheck_Analyzer(shape).IsValid()
    volume, center = _measure(solids)
    good = valid and closed
    items = [_Body(name, i, s, _bounds(s)) for i, s in enumerate(solids)] if good else []
    return {
        "solids": len(solids),
        "closed": closed,
        "valid": valid,
        "bounds_mm": list(_bounds(shape)),
        "volume_mm3": volume,
        "center_of_mass_mm": center,
        "usable": good,
    }, items


def _beam(spec, names):
    start = _vector(spec["start_mm"], 3)
    end = _vector(spec["end_mm"], 3)
    (radius,) = _vector((spec["radius_mm"],), 1)
    excluded = spec.get("exclude", [])
    if not isinstance(excluded, list) or not set(excluded) <= names:
        raise ValueError("Unknown beam exclusion")
    length = math.dist(start, end)
    if length <= 0 or radius <= 0 or not math.isfinite(length):
        raise ValueError("Expected a finite beam with positive radius and length")
    axis = gp_Ax2(gp_Pnt(*start), gp_Dir(*(b - a for a, b in zip(start, end))))
    tube = BRepPrimAPI_MakeCylinder(axis, radius, length).Shape()
    return tube, _bounds(tube), set(excluded)


def valid_solid(obj):
    return _closed(obj) and BRepCheck_Analyzer(obj).IsValid()


def segment(start, end):
    return BRepBuilderAPI_MakeEdge(gp_Pnt(*start), gp_Pnt(*end)).Edge()


def box_separated(body, box, margin):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

    check = BRepPrimAPI_MakeBox(gp_Pnt(*box[:3]), gp_Pnt(*box[3:])).Shape()
    gap = BRepExtrema_DistShapeShape(body, check)
    return bool(
        gap.IsDone() and gap.NbSolution() and not gap.InnerSolution() and gap.Value() > margin
    )


def distance(a, b):
    """Return nominal separation and a closest pair, rounded only for the report."""

    test = BRepExtrema_DistShapeShape(a, b)
    if not test.IsDone() or not test.NbSolution():
        raise ValueError("Distance algorithm failed")
    return dict(
        mm=round(test.Value(), 7),
        inside=bool(test.InnerSolution()),
        on_first_mm=[round(v, 6) for v in test.PointOnShape1(1).Coord()],
        on_second_mm=[round(v, 6) for v in test.PointOnShape2(1).Coord()],
    )


def _span(a, b):
    return [min(a[j + 3], b[j + 3]) - max(a[j], b[j]) for j in range(3)]


def _overlap(a, b):
    # The same body is reused in subsequent intersections and beam checks.
    args, tools = ShapeList(), ShapeList()
    args.Append(a)
    tools.Append(b)
    common = BRepAlgoAPI_Common()
    common.SetArguments(args)
    common.SetTools(tools)
    common.SetNonDestructive(True)
    common.SetToFillHistory(False)
    common.Build()
    if not common.IsDone() or common.Shape().IsNull():
        raise ValueError("Solid intersection failed")
    return sum(abs(_properties(piece).Mass()) for piece in members(common.Shape()))


def _audit(bodies, beams, report, intersection_issue=None):
    stats = report["counts"]
    stats["solid_pairs"] = math.comb(len(bodies), 2)
    stats["beam_solid_pairs"] = len(beams) * len(bodies)
    if stats["solid_pairs"] + stats["beam_solid_pairs"] > _MAX_PAIRS:
        raise ValueError("Pair budget exceeded")
    for a, b in combinations(bodies, 2):
        span = _span(a.box, b.box)
        if min(span) <= 0 or math.prod(span) <= _VOLUME_MM3:
            stats["box_separated_or_contact"] += 1
            continue
        if stats["boolean_tests"] + (2 if intersection_issue else 1) > _MAX_EXACT:
            raise ValueError("Boolean budget exceeded")
        stats["boolean_tests"] += 1
        try:
            volume = _overlap(a.solid, b.solid)
            if intersection_issue:
                stats["boolean_tests"] += 1
                reverse = _overlap(b.solid, a.solid)
                issue = intersection_issue(a.name, b.name, volume, reverse)
                if issue:
                    report["uncertain_contacts"].append(
                        dict(
                            instances=[a.name, b.name],
                            solid_indices=[a.index, b.index],
                            forward_mm3=volume,
                            reverse_mm3=reverse,
                            reason=issue,
                        )
                    )
                    continue
        except Exception as exc:
            report["issues"].append(f"Intersection unresolved for {a.name}/{b.name}: {exc}")
            continue
        if volume > _VOLUME_MM3:
            key = "internal_collisions" if a.name == b.name else "collisions"
            report[key].append(
                {
                    "instances": [a.name, b.name],
                    "solid_indices": [a.index, b.index],
                    "volume_mm3": volume,
                }
            )

    for index, spec in enumerate(beams):
        tube, box, excluded = _beam(spec, report["readback"].keys())
        for body in bodies:
            if body.name in excluded:
                stats["beam_excluded"] += 1
                continue
            if min(_span(body.box, box)) < -_BEAM_MM:
                stats["beam_box_separated"] += 1
                continue
            if stats["beam_distance_tests"] >= _MAX_EXACT:
                raise ValueError("Beam test budget exceeded")
            stats["beam_distance_tests"] += 1
            try:
                test = BRepExtrema_DistShapeShape(tube, body.solid)
                if not test.IsDone() or not test.NbSolution() or not math.isfinite(test.Value()):
                    raise ValueError("No distance solution")
                if test.Value() <= _BEAM_MM or test.InnerSolution():
                    report["obstructions"].append(
                        {
                            "beam_index": index,
                            "beam_id": spec.get("id"),
                            "instance": body.name,
                            "solid_index": body.index,
                            "gap_mm": test.Value(),
                        }
                    )
            except Exception as exc:
                report["issues"].append(f"Beam {index} unresolved at {body.name}: {exc}")


def verify(shapes: dict, path: Path, beams: list, *, intersection_issue=None) -> dict:
    """Check the emitted STEP, using its own bodies rather than the input shapes.

    Internal collisions belong to the imported instance, not a placement error.
    Solid contact is allowed, but any non-exempt beam contact is an obstruction.
    A failed predicate never becomes a pass just because another test succeeded.
    """
    report = {
        "state": "unknown",
        "scope": "static_closed_solids_and_supplied_beam_envelopes",
        "readback": {},
        "collisions": [],
        "internal_collisions": [],
        "obstructions": [],
        "issues": [],
        "counts": dict(
            box_separated_or_contact=0,
            boolean_tests=0,
            beam_excluded=0,
            beam_box_separated=0,
            beam_distance_tests=0,
        ),
        "tolerance": dict(overlap_mm3=_VOLUME_MM3, beam_mm=_BEAM_MM, bounds_mm=_LINEAR_MM),
        "manufacturing_released": False,
    }
    mismatch = False
    try:
        after = _readback(path)
        if after.keys() != shapes.keys():
            missing = sorted(shapes.keys() - after.keys())
            extra = sorted(after.keys() - shapes.keys())
            report["issues"].append(f"STEP instance mismatch: missing={missing}, extra={extra}")
            mismatch = True
        bodies = []
        for name, shape in after.items():
            data, pieces = _inspect(name, shape)
            report["readback"][name] = data
            if not data["usable"]:
                report["issues"].append(f"Invalid, open or non-solid geometry: {name}")
            if name in shapes:
                source = shapes[name]
                reference = members(source)
                data["delta_bbox_mm"] = max(
                    abs(x - y) for x, y in zip(data["bounds_mm"], _bounds(source))
                )
                v, center = _measure(reference)
                data["delta_center_mm"] = math.dist(center, data["center_of_mass_mm"])
                data["delta_volume_mm3"] = data["volume_mm3"] - v
                if (
                    data["solids"] != len(reference)
                    or data["delta_bbox_mm"] > _LINEAR_MM
                    or data["delta_center_mm"] > _LINEAR_MM
                    or not math.isclose(v, data["volume_mm3"], rel_tol=1e-7, abs_tol=1e-3)
                ):
                    report["issues"].append(f"STEP geometry mismatch: {name}")
                    mismatch = True
            bodies.extend(pieces)
        if intersection_issue:
            report["uncertain_contacts"] = []
        _audit(bodies, beams, report, intersection_issue)
    except Exception as exc:
        report["issues"].append(f"Incomplete CAD verification: {exc}")
    if mismatch or report["collisions"] or report["internal_collisions"] or report["obstructions"]:
        report["state"] = "fail"
    elif not report["issues"] and not report.get("uncertain_contacts"):
        report["state"] = "pass"
    return report
