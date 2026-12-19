"""Left-to-right optical schematics. Coordinates describe dependencies, never a board."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
from html import escape
from unicodedata import category, east_asian_width

from hksop.language import core

_NAVY = "#173450"
_BLUE = "#147592"
_GREEN = "#087865"
_AMBER = "#a05913"
_MUTED = "#546c81"
_MID = "#9fb8c5"
_PAPER = "#ffffff"
_BEAM = "#23869c"
_NAMES = {
    "input": "Input",
    "output": "Output",
    "source": "Source",
    "end": "Termination",
    "mirror": "Mirror",
    "lens": "Lens",
    "hwp": "Half-wave plate",
    "qwp": "Quarter-wave plate",
    "dual": "Wave plates",
    "pbs": "Polarizing splitter",
    "sampler": "Beam splitter",
    "split": "Split",
    "coupler": "Fiber coupler",
    "aom": "AOM",
    "aom_rf": "RF AOM",
    "isolator": "Isolator",
    "space": "Free space",
    "q_space": "Free space",
    "space+q_space": "Free space",
    "expr": "Transform",
    "identity": "Identity",
    "merge": "Combine",
    "unknown": "Unresolved",
}


def _safe(value):
    text = "".join(c for c in str(value) if category(c) not in ("Cc", "Cf", "Cs", "Cn"))
    return escape(text)


def _short(text, limit):
    """Use cell widths for Latin and CJK labels. Full names remain in SVG titles."""
    width = 0
    for i, c in enumerate(text):
        width += 2 if east_asian_width(c) in ("F", "W") else 1
        if width > limit:
            return text[: max(0, i - 1)] + "…"
    return text


def _text(x, y, label, size=12, color=_NAVY, weight=500, align="middle", mono=False):
    font = ' font-family="Menlo,Consolas,monospace"' if mono else ""
    return (
        f'<text x="{x}" y="{y}" text-anchor="{align}" font-size="{size}" '
        f'font-weight="{weight}" fill="{color}"{font}>{_safe(label)}</text>'
    )


def _value(doc, value, unit=""):
    if isinstance(value, str) and value.startswith("@"):
        f = doc.get("factors", {}).get(value[1:], {})
        if f.get("value") not in (None, "*"):
            return _value(doc, f["value"], f.get("unit", unit))
        return value
    if type(value) not in (int, Fraction):
        return "?"
    try:
        label = format(float(value), ".6g")
        if Fraction(label) != value:
            label = "≈" + label
    except (OverflowError, ValueError):
        return "…"
    return label + ({"deg": "°", "urad": " µrad", "um": " µm", "": ""}.get(unit, " " + unit))


def _terminal(doc, port):
    state = doc["vectors"][port].get("v", {})
    fields = {"lambda": "nm", "power": "mW", "freqShift": "MHz"}
    units = doc.get("units", {})
    details = []
    for k, default in fields.items():
        if k in state and (k != "freqShift" or state[k]):
            unit = units.get(k, default)
            details.append(
                _value(doc, state[k], unit.get("unit") if isinstance(unit, dict) else unit)
            )
    for c in doc.get("constraints", []):
        if c["lhs"] == port + ".power" and c["use"] in ("target", "accept"):
            sign = {">=": "≥", "<=": "≤", "==": "="}[c["cmp"]]
            unit = units.get("power", "mW")
            if isinstance(unit, str) and type(c["rhs"]) in (int, Fraction):
                details.append("Goal " + sign + " " + _value(doc, c["rhs"], unit))
    return " · ".join(details)


def _detail(doc, op, p):
    def val(key, unit):
        return _value(doc, p.get(key), unit)

    if op in ("aom", "aom_rf"):
        return val("rf", "MHz") + (" · " + val("drive", "W") if "drive" in p else "")
    if op == "lens":
        return "f " + val("focal", "mm")
    if op in ("space", "q_space", "space+q_space"):
        return val("length", "mm")
    if op in ("hwp", "qwp"):
        return "θ " + val("axis", "deg")
    if op == "dual":
        return val("hwp", "deg") + " / " + val("qwp", "deg")
    if op == "mirror":
        controls = [
            v
            for key in ("turn", "tilt")
            for v in p.get(key, [])
            if isinstance(v, str) and v.startswith("@")
        ]
        return " · ".join(controls)
    if op == "sampler":
        return "R " + val("reflectance", "")
    if "eta" in p:
        return "η " + val("eta", "")
    return ""


@dataclass(eq=False)
class _Node:
    key: str
    op: str
    rank: int
    label: str = ""
    detail: str = ""
    hardware: str = ""
    visit: str = ""
    title: str = ""
    incoming: list = field(default_factory=list)
    outgoing: list = field(default_factory=list)
    x: int = 0
    y: int = 0

    @property
    def half(self):
        return max(24, 14 + 18 * (max(len(self.incoming), len(self.outgoing)) - 1))

    @property
    def height(self):
        return 36 if self.op == "relay" else 2 * self.half + 100


@dataclass(eq=False)
class _Link:
    start: _Node
    end: _Node
    port: str
    length: str = ""
    span: str = ""
    label: str = ""
    title: str = ""

    def offset(self, forward):
        ports = self.start.outgoing if forward else self.end.incoming
        return 18 * (2 * ports.index(self) + 1 - len(ports))


def _graph(doc, order):
    """Flatten group boundaries and route long edges via reserved intermediate lanes."""
    maps = doc["maps"]
    root = maps[doc["root"]]
    bindings = doc.get("meta", {}).get("resolution", {}).get("bindings", {})
    parents = {child: k for k, m in maps.items() for child in m.get("children", [])}
    suffixes = Counter(k.split("__")[-1] for k in order)

    def caption(k):
        suffix = k.split("__")[-1]
        return suffix if suffixes[suffix] == 1 else k

    def path(k):
        labels = [k]
        while k in parents:
            k = parents[k]
            labels.append(k)
        return " / ".join(reversed(labels))

    nodes, links = [], []
    writers, spans = {}, {}
    reads = Counter(v for k in order for v in maps[k]["in"])
    for v in root["in"]:
        node = _Node(v, "input", 0, v, _terminal(doc, v), title=v)
        writers[v] = node
        nodes.append(node)

    def connect(v, dst):
        src = writers[v]
        label = v.split("__")[-1]
        edge = _Link(src, dst, v, label=label, title=v)
        if v in spans:
            key, length = spans[v]
            before = maps[key]["in"][0]
            edge.span, edge.length = key, length
            edge.label = caption(key).removeprefix("Space_").replace("_to_", " → ")
            edge.title = f"{path(key)} · {length} · {before} → {v}"
        elif src.op == "input" or dst.op == "output":
            edge.label = ""
        src.outgoing.append(edge)
        dst.incoming.append(edge)
        links.append(edge)

    for key in order:
        m = maps[key]
        # Compiled expressions retain their original operation in the binding.
        info = bindings.get(key, {}) if m["op"] == "expr" else {}
        op = info.get("op", m["op"]).removeprefix("bench_")
        p = info.get("params", m.get("params", {}))
        ins, outs = m["in"], m["out"]
        detail = _detail(doc, op, p)
        if (
            op in ("space", "space+q_space", "q_space")
            and len(ins) == len(outs) == 1
            and ins[0] not in spans
            and reads[outs[0]] <= 1
            and "hardware" not in m
            and "eta" not in p
            and len(order) > 1
        ):
            writers[outs[0]] = writers[ins[0]]
            spans[outs[0]] = (key, detail)
            continue
        if op in ("end", "source", "merge"):
            detail, op = op, "unknown"
        elif op == "expr":
            if not outs:
                op = "end"
            elif not ins:
                op = "source"
            elif len(ins) > 1:
                op = "merge"
        label = caption(key)
        if op not in _NAMES or op in ("input", "output"):
            detail, op = op, "unknown"
        hardware = m.get("hardware") or p.get("device", "")
        hardware = hardware if isinstance(hardware, str) else ""
        title = f"{path(key)} · {info.get('op', m['op'])}"
        title += " · " + ", ".join(ins) + " → " + ", ".join(outs)
        if hardware:
            title += " · " + hardware
        if op in ("aom", "aom_rf") and p.get("order") in (1, -1, 0):
            title += f" · order {int(p['order']):+d}"
            if p.get("calibration", {}).get("source") == "synthetic":
                title += " · synthetic calibration"
        rank = 1 + max((writers[v].rank for v in ins), default=-1)
        node = _Node(key, op, rank, label, detail, hardware, title=title)
        nodes.append(node)
        for v in ins:
            connect(v, node)
        for v in outs:
            writers[v] = node
    last = 1 + max(n.rank for n in nodes)
    for v in root["out"]:
        node = _Node(v, "output", last, v, _terminal(doc, v), title=v)
        nodes.append(node)
        connect(v, node)

    visits = Counter(n.hardware for n in nodes if n.hardware)
    seen = Counter()
    for n in nodes:
        if visits[n.hardware] > 1:
            seen[n.hardware] += 1
            n.visit = f"{_short(n.hardware, 11)} · {seen[n.hardware]}/{visits[n.hardware]}"
        if n.key in maps:
            # A contracted space has a new wire ID. Recover the original port order.
            ports = maps[n.key]["out"]
            n.outgoing.sort(key=lambda e: ports.index(maps[e.span]["in"][0] if e.span else e.port))
            if n.op in ("pbs", "sampler") and len(ports) == 2:
                for e in n.outgoing:
                    if e.span and caption(e.span).startswith("Space_"):
                        e.label = ""
                    index = ports.index(maps[e.span]["in"][0] if e.span else e.port)
                    e.label = ("T" if index == 0 else "R") + (" · " + e.label if e.label else "")

    # Split long edges to reserve empty rows through every intervening layer.
    for edge in list(links):
        original = edge.end
        while edge.end.rank > edge.start.rank + 1:
            mid = _Node("", "relay", edge.start.rank + 1)
            nodes.append(mid)
            edge.end = mid
            mid.incoming.append(edge)
            tail = _Link(mid, original, edge.port, title=edge.port)
            original.incoming[original.incoming.index(edge)] = tail
            mid.outgoing.append(tail)
            links.append(tail)
            edge = tail
    return nodes, links


def _tree_rows(columns):
    """Keep each terminal path straight, including short paths to a dump."""
    heights = {}
    for layer in reversed(columns):
        for n in layer:
            heights[n] = max(n.height, sum(heights[e.end] for e in n.outgoing))
    top = {}
    height = 0
    for layer in columns:
        for n in layer:
            if not n.incoming:
                top[n] = height
                height += heights[n]
            n.y = top[n] + heights[n] // 2
            y = top[n]
            for e in n.outgoing:
                top[e.end] = y
                y += heights[e.end]
    return height


def _dag_rows(columns):
    """Barycentric ordering, then pack each layer with fixed label clearances."""
    for layer in columns:
        for i, n in enumerate(layer):
            n.y = i * 150
    for _ in range(3):
        for forward in (True, False):
            for layer in columns if forward else reversed(columns):

                def order(n):
                    neighbors = n.incoming if forward else n.outgoing
                    if not neighbors:
                        return n.y
                    return sum(
                        (e.start if forward else e.end).y + e.offset(forward) for e in neighbors
                    ) / len(neighbors)

                layer.sort(key=order)
                for i, n in enumerate(layer):
                    n.y = i * 150

    height = max(sum(n.height for n in layer) for layer in columns)
    for layer in columns:
        y = (height - sum(n.height for n in layer)) // 2
        for n in layer:
            n.y = y + n.height // 2
            y += n.height
    # Preserve straight runs where possible and center forks on their daughters.
    for _ in range(3):
        for layer in reversed(columns[:-1]):
            y = 0
            for n in layer:
                if n.outgoing:
                    ys = [e.end.y + e.offset(False) for e in n.outgoing]
                    n.y = (max(ys) + min(ys)) // 2
                n.y = max(n.y, y + n.height // 2)
                y = n.y + n.height // 2
            y = height
            for n in reversed(layer):
                n.y = min(n.y, y - n.height // 2)
                y = n.y - n.height // 2

    return height


def _layout(nodes):
    layers = defaultdict(list)
    for n in nodes:
        layers[n.rank].append(n)
    columns = [layers[i] for i in sorted(layers)]
    height = _tree_rows(columns) if all(len(n.incoming) <= 1 for n in nodes) else _dag_rows(columns)
    x = 91
    for layer in columns:
        straight = True
        for n in layer:
            n.x = x
            n.y += 100
        for n in layer:
            for e in n.outgoing:
                if n.y + e.offset(True) != e.end.y + 100 + e.offset(False):
                    straight = False
        x += 152 if straight else 224
    return max(680, columns[-1][0].x + 91), height + 174


# Paths are in an optical symbol's local frame, centered on the beam.
_GLYPHS = {
    "input": "M-11 0H10M2 -8L10 0 2 8",
    "output": "M-12 0H5M-2 -7L5 0 -2 7M11 -11V11",
    "mirror": "M-14 0H0V-14M-12 -12L12 12M-12 -7L7 12M-8 -3L-11 0M-3 2L-6 5M2 7L-1 10",
    "lens": "M0 -16Q-12 0 0 16Q12 0 0 -16ZM-16 -8H-6M-16 8H-6M6 -8L16 0 6 8",
    "space": "M-15 0H15M9 -6L15 0 9 6M-15 -6V6",
    "pbs": "M-12 -12H12V12H-12ZM-12 12L12 -12M-18 0H18M0 0V17",
    "sampler": "M-12 12L12 -12M-16 0H16M0 0V16M-8 12L12 -8",
    "split": "M-15 0H-4L6 -9H15M-4 0L6 9H15",
    "merge": "M-15 -9H-6L4 0H15M-15 9H-6L4 0",
    "coupler": "M-17 -3H-7V3H-17M-7 0L7 -10M-7 0L7 10M8 -13Q0 0 8 13ZM11 -8H17M11 8H17",
    "isolator": "M-15 0H15M-8 -11V11L8 0ZM8 -11V11",
    "end": "M-15 0H0M-8 -12H10V12H-8M-7 -7L-2 -12M3 12L10 5M-7 9L10 -8",
    "source": "M-15 -8H0V8H-15ZM0 0H16M5 -5L14 -10M5 5L14 10",
    "aom": "M-15 10L-9 -10H15L9 10ZM-17 0H0L17 -6M-7 15H7M-6 -7V-3M0 -7V-3M6 -7V-3",
    "identity": "M-14 0H14M8 -6L14 0 8 6",
}


def _symbol(n):
    if n.op in ("hwp", "qwp", "dual"):
        text = {"hwp": "λ/2", "qwp": "λ/4", "dual": "λ×2"}[n.op]
        return (
            '<circle r="16" fill="none" stroke="currentColor" stroke-width="1.5"/>'
            '<path d="M-10 16L-5 9M10 -16L5 -9" stroke="currentColor" stroke-width="2"/>'
            + _text(0, 4, text, 13, "currentColor", 700)
        )
    key = {"q_space": "space", "space+q_space": "space", "aom_rf": "aom"}.get(n.op, n.op)
    if key in _GLYPHS:
        return (
            f'<path d="{_GLYPHS[key]}" fill="none" stroke="currentColor" '
            'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'
        )
    return _text(0, 7, "?" if n.op == "unknown" else "ƒ", 23, "currentColor", 700)


def _node(n):
    if n.op == "relay":
        return ""
    terminal = n.op in ("input", "output")
    tone = _GREEN if terminal else _AMBER if n.op == "unknown" else _BLUE
    fill = "#e8f7f1" if terminal else "#fff4e3" if n.op == "unknown" else "#eef7fa"
    dash = ' stroke-dasharray="5 3"' if n.op == "unknown" else ""
    attr = "port" if terminal else "map"
    h = n.half
    title = n.title + (" · " + n.detail if n.detail else "")
    elements = [
        f'<g transform="translate({n.x} {n.y})" data-{attr}="{_safe(n.key)}" '
        f'data-kind="{n.op}" color="{tone}"><title>{_safe(title)}</title>',
        f'<rect x="-24" y="{-h}" width="48" height="{2 * h}" rx="{24 if terminal else 10}" '
        f'fill="{fill}" stroke="{tone}" stroke-width="1.6"{dash}/>',
        _symbol(n),
        _text(0, -h - 11, _short(n.label, 16), 13, _NAVY, 700, mono=True),
        _text(0, h + 19, _NAMES[n.op], 12, tone, 650),
    ]
    if n.detail:
        elements.append(_text(0, h + 36, _short(n.detail, 19), 11, _MUTED, mono=True))
    if n.visit:
        elements.append(_text(0, -h - 29, _short(n.visit, 20), 10, _GREEN, 600, mono=True))
    return "".join(elements) + "</g>"


def _wire(edge):
    a, b = edge.start, edge.end
    x = a.x if a.op == "relay" else a.x + 24
    y = a.y + edge.offset(True)
    right = b.x if b.op == "relay" else b.x - 26
    end = b.y + edge.offset(False)
    d = f"M{x} {y}"
    if y != end:
        # Only bend in the gutter between label areas. White underlays make
        # crossing wires visually distinct from actual connection points.
        u, v = a.x + 112, b.x - 70
        d += f"H{u}C{u + 20} {y} {v - 20} {end} {v} {end}"
    d += f"H{right}"
    extra = f' data-map="{_safe(edge.span)}"' if edge.span else ""
    elements = [
        f'<g data-vector="{_safe(edge.port)}"{extra}><title>{_safe(edge.title)}</title>',
        f'<path d="{d}" stroke="white" stroke-width="6" fill="none"/>',
        f'<path d="{d}" stroke="{_BEAM}" stroke-width="2" fill="none"/>',
    ]
    if b.op != "relay":
        elements.append(f'<path d="M{right} {end}l-9 -4v8Z" fill="{_BEAM}"/>')
    if edge.label or edge.length:
        mid = a.x + (76 if y == end and b.x - a.x == 152 else 67)
        elements.append(_text(mid, y - 7, _short(edge.label, 12), 10, _MUTED, mono=True))
        if edge.length:
            elements.append(_text(mid, y + 15, _short(edge.length, 12), 11, _BLUE, mono=True))
    return "".join(elements) + "</g>"


def render(document: dict) -> str:
    """Return a standalone logic SVG from an HKSOP document or design envelope."""
    core.check(isinstance(document, dict), "Expected an optical graph")
    if document.get("format") == "HKSOP-Design/1":
        document = document.get("document")
    core.check(isinstance(document, dict), "Missing optical document")
    doc = core.loads(core.dumps(document))
    order = core.validate(doc)
    nodes, links = _graph(doc, order)
    width, height = _layout(nodes)
    shift = (width - max(n.x for n in nodes) - 91) // 2
    for n in nodes:
        n.x += shift
    root = doc["maps"][doc["root"]]
    unresolved = sum(n.op == "unknown" for n in nodes)
    summary = f"{len(root['in'])} IN   /   {len(root['out'])} OUT   /   {len(order)} MAPS"
    status = f"{unresolved} UNRESOLVED" if unresolved else doc["mode"].upper()
    footer = (
        "Propagation lengths shown on beams"
        if any(link.span for link in links)
        else "Beam direction"
    )
    if any(n.visit for n in nodes):
        footer = "i/n = visit to the same optic"
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="Helvetica Neue,Arial,sans-serif" '
        'role="img" aria-labelledby="title description">',
        f'<title id="title">Optical logic · {_safe(doc["id"])}</title>',
        '<desc id="description">Beam paths read left to right. Hover over a symbol or '
        "a beam for its identifiers. This drawing is not a mechanical layout.</desc>",
        f'<rect width="{width}" height="{height}" fill="{_PAPER}"/>',
        f'<rect width="{width}" height="76" fill="#f3f7fa"/>',
        f'<path d="M0 76H{width}M0 {height - 53}H{width}" stroke="#d8e3eb"/>',
        f'<rect x="27" y="19" width="4" height="38" rx="2" fill="{_BLUE}"/>',
        _text(44, 29, "HKSOP   /   OPTICAL LOGIC", 11, _BLUE, 700, "start"),
        _text(44, 55, _short(doc["id"], 28), 20, _NAVY, 700, "start", True),
        _text(width - 28, 30, status, 12, _AMBER if unresolved else _BLUE, 700, "end"),
        _text(width - 28, 54, summary, 12, _MUTED, 500, "end", True),
        *(_wire(e) for e in links),
        *(_node(n) for n in nodes),
        f'<path d="M28 {height - 26}h30m-6 -4l6 4 -6 4" fill="none" stroke="{_BEAM}" stroke-width="2"/>',
        _text(70, height - 22, footer, 12, _MUTED, 500, "start"),
        _text(width - 28, height - 22, "LOGIC ONLY   /   NOT TO SCALE", 11, _MUTED, 600, "end"),
        "</svg>",
    ]
    return "\n".join(svg) + "\n"
