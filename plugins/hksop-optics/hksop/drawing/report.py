"""Offline optical design review. Only fixed, known sibling files can become links."""

from html import escape
from math import isfinite
from numbers import Real

__all__ = ["render"]

_STAGES = ("logic", "plan", "assembly")
_LABELS = {
    "logic": ("光路逻辑图", "Optical schematic"),
    "plan": ("板上俯视图", "Board plan"),
    "assembly": ("三维装配", "3D assembly"),
    "checks": ("验收结果", "Verification"),
}
_STATES = {
    "pass": ("通过", "Passed"),
    "fail": ("未通过", "Failed"),
    "unknown": ("待核实", "Unresolved"),
    "skipped": ("未执行", "Not run"),
    "available": ("可查看", "Available"),
    "partial": ("仅 STEP", "STEP only"),
    "absent": ("未生成", "Unavailable"),
}


def _text(zh, en):
    return f'<span lang="zh">{escape(zh)}</span><span lang="en">{escape(en)}</span>'


def _state(row):
    if row is None:
        return "skipped"
    value = row.get("state")
    return value if value in ("pass", "fail", "unknown") else "unknown"


def _badge(state):
    label = _text(*_STATES[state])
    return f'<span class="badge {state}">{label}</span>'


def _link(files, name, zh, en, style=""):
    if name not in files:
        return ""
    label = _text(zh, en)
    return f'<a class="{style}" href="{name}">{label} <span aria-hidden="true">↗</span></a>'


def _figure(key, filename):
    options = []
    for i, label in enumerate((_text("适应宽度", "Fit"), "150%", "250%")):
        checked = " checked" if i == 0 else ""
        options.append(
            f'<input type="radio" name="zoom-{key}" id="{key}-z{i}" class="z{i}"{checked}>'
            f'<label for="{key}-z{i}">{label}</label>'
        )
    return (
        f'<figure><div class="zoom">{"".join(options)}'
        f'<div class="canvas" tabindex="0"><img src="{filename}" '
        f'alt="{" / ".join(_LABELS[key])}"></div></div></figure>'
    )


def _facts(rows):
    entries = []
    for zh, en, value in rows:
        if value is None:
            continue
        entries.append(f"<div><dt>{_text(zh, en)}</dt><dd>{escape(str(value))}</dd></div>")
    return "<dl>" + "".join(entries) + "</dl>" if entries else ""


def _issues(row):
    if not row:
        return ""
    messages = [row["reason"]] if row.get("reason") else []
    messages.extend(row.get("issues") or [])
    if not messages:
        return ""
    return '<ul class="issues">' + "".join(f"<li>{escape(str(m))}</li>" for m in messages) + "</ul>"


def _measure(value, *, diameter=False, angle=False, signed=False):
    """Format supplied evidence without turning missing data or tiny margins into zero."""
    if isinstance(value, bool) or not isinstance(value, Real):
        return "—"
    try:
        number = float(value) * (2 if diameter else 1)
    except OverflowError:
        return "—"
    if not isfinite(number) or (value and not number):
        return "—"
    if (diameter and number <= 0) or (angle and number > 90) or (not signed and number < 0):
        return "—"
    label = f"{number:.3f}".rstrip("0").rstrip(".") if number else "0"
    if number and (abs(number) < 0.001 or abs(number) >= 10000):
        label = f"{number:.3g}"
    if signed and number > 0:
        label = "+" + label
    return label + ("°" if angle else " mm")


def _apertures(items):
    """One row per optical visit, including repeat visits to the same mounted part."""
    if not isinstance(items, dict) or not items:
        return "<p>" + _text("暂无通光孔径记录。", "No aperture data available.") + "</p>"
    headings = [
        _text("元件", "Component"),
        _text("光斑直径", "Beam diameter"),
        _text("入射角", "Incidence"),
        _text("投影净直径", "Projected clear diameter"),
        _text("径向余量", "Radial margin"),
        _text("状态", "Status"),
    ]
    header = "".join(f'<th scope="col">{item}</th>' for item in headings)
    rows = []
    for key, item in items.items():
        record = item if isinstance(item, dict) else {}
        values = [
            _measure(record.get("radius_mm"), diameter=True),
            _measure(record.get("incidence_deg"), angle=True),
            _measure(record.get("projected_clear_mm")),
            _measure(record.get("margin_mm"), signed=True),
        ]
        state = _state(record)
        if state == "pass" and "—" in values:
            state = "unknown"
        station = record.get("station")
        label = str(key) if not station or station == key else f"{key} · {station}"
        sku = record.get("sku")
        part = escape(label) + (f"<small>{escape(str(sku))}</small>" if sku else "")
        cells = "".join(
            f'<td><span class="metric" aria-hidden="true">{title}</span>{value}</td>'
            for title, value in zip(headings[1:-1], values, strict=True)
        )
        rows.append(f'<tr><th scope="row">{part}</th>{cells}<td>{_badge(state)}</td></tr>')
    title = _text("通光孔径检查", "Clear aperture checks")
    note = _text(
        "光斑直径按 1/e² 光强计算。投影净直径取光束法截面上的短轴，径向余量已扣除偏心和所需半径。",
        "Beam diameters use the 1/e² intensity level. The projected diameter is the minor axis "
        "normal to the beam. Radial margin accounts for decentering and the required radius.",
    )
    return (
        f'<table class="apertures"><caption>{title}</caption><thead><tr>{header}</tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table><p class="aperture-note">{note}</p>'
    )


def _drawing(key, row, files):
    if key == "logic":
        image = "01-logic.svg"
        links = _link(files, "01-trace.json", "工作点计算结果", "Working-point trace")
        data = ""
        if row is not None:
            guidance = _text(
                "图中连线表示光的传播关系。光学约束仅在给定工作点核对。",
                "Links indicate propagation. Optical constraints apply at the stated "
                "working point only.",
            )
            data = f"<p>{guidance}</p>"
            outputs = row.get("outputs")
            if outputs:
                data += _facts([("输出端", "Outputs", "  ·  ".join(map(str, outputs)))])
    else:
        image = "02-board.svg"
        links = _link(files, "02-scene.json", "坐标与器件绑定", "Scene and bindings")
        links += _link(files, "02-apertures.json", "孔径检查明细", "Aperture details")
        links += _link(files, "selection.json", "候选与重排历史", "Candidates and ranking history")
        links += _link(files, "resolved.json", "复核的完整输入", "Full review input")
        data = ""
        if row is not None:
            data = _facts(
                [
                    ("物理站点", "Stations", row.get("stations")),
                    ("器件库版本", "Library revision", row.get("library_revision")),
                ]
            )
    links = _link(files, image, "打开原图", "Open SVG") + links
    figure = _figure(key, image) if image in files else ""
    if key == "plan" and row is not None and "apertures" in row:
        figure += _apertures(row["apertures"])
    return data + _issues(row) + figure, links


def _assembly(files):
    viewer = _link(files, "03-viewer.html", "打开三维查看器", "Open 3D viewer", "primary")
    step = _link(files, "03-assembly.step", "装配 STEP", "Assembly STEP")
    content = ""
    if "03-preview.png" in files:
        content = (
            '<a href="03-preview.png"><img class="preview" src="03-preview.png" '
            'alt="装配预览 / Assembly preview"></a>'
        )
    if viewer:
        content += (
            "<p>"
            + _text(
                "可在三维查看器中旋转、缩放装配，核对光路和器件位置。",
                "Rotate and zoom the assembly to inspect the beam paths and hardware.",
            )
            + "</p>"
        )
    elif step:
        content += (
            "<p>"
            + _text(
                "已生成 STEP 装配文件，未生成交互视图。",
                "The STEP assembly is available without an interactive view.",
            )
            + "</p>"
        )
    return content, viewer + step


def _checks(row, files):
    link = _link(files, "03-verification.json", "查看验收明细", "Verification details")
    if row is None:
        return "", link
    counts = row.get("counts") or {}
    content = _issues(row)
    content += _facts(
        [
            ("部件间干涉", "Part collisions", row.get("collisions")),
            ("部件内干涉", "Internal collisions", row.get("internal_collisions")),
            ("光束遮挡", "Obstructions", row.get("obstructions")),
            ("实体配对", "Solid pairs", counts.get("solid_pairs")),
            ("光束与实体配对", "Beam–solid pairs", counts.get("beam_solid_pairs")),
            ("豁免配对", "Exempt pairs", counts.get("beam_excluded")),
        ]
    )
    if link:
        content += (
            "<p>"
            + _text(
                "静态检查按给定光束半径和豁免清单执行。动态行程、镀膜性能与加工质量另行验证。",
                "Static checks use the stated beam radii and exemptions. Motion, coating "
                "performance and manufacturing quality need separate verification.",
            )
            + "</p>"
        )
    else:
        content += (
            "<p>" + _text("未生成验收明细。", "No verification record was generated.") + "</p>"
        )
    return content, link


def render(manifest) -> str:
    """Build a read-only, bilingual index directly from a realization manifest."""
    files = manifest["files"]
    rows = {item["stage"]: item for item in manifest["stages"]}
    through = manifest["through"]
    if through not in _STAGES:
        raise ValueError("unexpected realization stage")
    status = {key: _state(rows.get(key)) for key in _STAGES}
    status["checks"] = status["assembly"]
    if "03-viewer.html" in files:
        status["assembly"] = "available"
    elif "03-assembly.step" in files:
        status["assembly"] = "partial"
    elif "assembly" in rows:
        status["assembly"] = "absent"
    nav, sections = [], []
    for i, (key, title) in enumerate(_LABELS.items(), 1):
        row = rows.get("assembly" if key == "checks" else key)
        state = status[key]
        label = _text(*title)
        nav.append(f'<a href="#{key}"><span class="seq {state}">{i:02}</span>{label}</a>')
        if key == "assembly":
            content, links = _assembly(files)
        elif key == "checks":
            content, links = _checks(row, files)
        else:
            content, links = _drawing(key, row, files)
        if row is None:
            outside = min(i, 3) > _STAGES.index(through) + 1
            why = (
                _text("本次未请求此步骤。", "Outside the requested scope.")
                if outside
                else _text("流程未进入此步骤。", "The workflow stopped before this step.")
            )
            content = f"<p>{why}</p>" + content
        actions = f'<div class="links">{links}</div>' if links else ""
        sections.append(
            f'<section id="{key}" data-state="{state}"><header><h2>'
            f'<span class="number">{i:02}</span>{label}</h2>{_badge(state)}</header>'
            f"{content}{actions}</section>"
        )
    request = _link(files, "request.json", "设计输入", "Request")
    summary = _text("光路设计复核", "Optical design review")
    title = manifest.get("design_id") or manifest.get("title")
    subtitle = f'<p class="project">{escape(str(title))}</p>' if title else ""
    note = _text("仅供设计复核，未经制造放行。", "Design review only. No manufacturing release.")
    scope = _text("复核至", "Requested through")
    return (
        _HEAD
        + '<input type="checkbox" id="english" aria-label="English / 中文">'
        + '<div class="sheet"><header class="bar"><strong>HKSOP <span>/</span> LAYER</strong>'
        + f'{request}<a href="manifest.json">{_text("文件清单", "Manifest")} ↗</a>'
        + '<label for="english"><span lang="zh">English</span><span lang="en">中文</span></label>'
        + f"</header><main><aside><h1>{summary}</h1>{subtitle}"
        + f'<div class="scope">{scope} · {_text(*_LABELS[through])}</div>'
        + f"{_badge(_state(manifest))}<nav>{''.join(nav)}</nav>"
        + f'<p class="note">{note}</p></aside><article>{"".join(sections)}</article></main>'
        + "</div></body></html>"
    )


_HEAD = """<!doctype html>
<html lang="zh-Hans"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; style-src 'unsafe-inline'; img-src 'self' file:; base-uri 'none'; form-action 'none'">
<title>光路设计复核 · Optical design review | HKSOP Layer</title>
<style>
:root{color-scheme:light;--ink:#15334a;--green:#00776d;--muted:#53697b;--rule:#d5dfe4}
*{box-sizing:border-box}
body{margin:0;background:#f4f7f8;color:var(--ink);overflow-wrap:anywhere;
font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
h1,h2,p,figure,dl,dd{margin:0}
a{color:var(--green);text-decoration:none;font-weight:600}
a:hover{text-decoration:underline;text-underline-offset:4px}
a:focus-visible,input:focus-visible+label,#english:focus-visible~.sheet .bar label,
.canvas:focus-visible{outline:3px solid #148bb2;outline-offset:4px}
input{position:absolute;width:1px;height:1px;clip-path:inset(50%);overflow:hidden}
label{cursor:pointer;user-select:none}
#english:not(:checked)~.sheet [lang=en],#english:checked~.sheet [lang=zh]{display:none}
.sheet{max-width:1520px;margin:auto;padding:0 clamp(16px,4vw,68px) 68px}
.bar,header,h2,.links,nav a,.zoom{display:flex;align-items:center}
.bar{height:76px;border-bottom:1px solid #bdcdd5;gap:24px;font-size:14px}
.bar strong{margin-right:auto;font-size:17px;letter-spacing:1.6px}
.bar strong span{color:var(--green);margin:0 5px}
.bar label{border:1px solid #beced6;padding:4px 12px;border-radius:6px;font-weight:600}
.bar label:hover{background:white}
main{display:grid;grid-template-columns:minmax(205px,20%) minmax(0,1fr);
gap:clamp(22px,3vw,55px);align-items:start;margin-top:35px}
aside{position:sticky;top:30px}
h1{font-size:clamp(26px,2.35vw,36px);line-height:1.24;letter-spacing:-.04em}
.project{font:600 15px/1.6 ui-monospace,Menlo,monospace;color:var(--green);margin-top:8px}
.scope,.note{font-size:14px;color:var(--muted);margin:17px 0 9px}
nav{margin-top:28px;border-block:1px solid var(--rule);padding:12px 0}
nav a{gap:12px;color:var(--ink);padding:10px 0}
nav a:hover{color:var(--green)}
.seq,.number{font:600 14px ui-monospace,Menlo,monospace;letter-spacing:.04em}
.seq{padding:5px 7px;border-radius:5px}
article{display:grid;gap:22px;grid-template-columns:minmax(0,1fr)}
section{background:white;border:1px solid var(--rule);border-radius:12px;
padding:clamp(16px,2.1vw,32px);scroll-margin:20px}
section:target{border-color:#6caaa4}
section header{justify-content:space-between;gap:14px;flex-wrap:wrap}
h2{font-size:22px;line-height:1.35;gap:12px;letter-spacing:-.02em}
.number{font-size:16px;color:var(--green);border-right:1px solid #bccfd4;padding-right:12px}
.badge{display:inline-block;padding:4px 12px;border-radius:30px;font-size:13px;font-weight:650}
.pass,.available{background:#ddf4eb;color:#006351}
.unknown,.partial{background:#fff0d4;color:#905500}
.fail{background:#fde6e3;color:#a33724}
.skipped,.absent{background:#e9eef2;color:#576878}
section p{color:var(--muted);margin-top:14px}
.issues{margin:18px 0 0;padding:12px 16px;list-style:none;color:#86430a;
background:#fff6e7;border-left:3px solid #cd8120;white-space:pre-wrap}
[data-state=fail] .issues{color:#912b22;background:#fff1ef;border-color:#bb4434}
.issues li+li{margin-top:6px}
dl{display:flex;gap:12px 38px;flex-wrap:wrap;margin-top:16px}
dt{font-size:13px;color:var(--muted)}
dd{font-weight:650;font-variant-numeric:tabular-nums}
#checks dl{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:0;
padding-block:10px;border-block:1px solid var(--rule)}
#checks dl div{padding:7px 0}
#checks dd{font-size:24px}
.zoom{flex-wrap:wrap;justify-content:flex-end;margin-top:16px;gap:4px}
.zoom label{font-size:13px;padding:4px 12px;border-radius:5px;color:var(--muted);
font-variant-numeric:tabular-nums}
.zoom label:hover{background:#eff5f6}
.zoom input:checked+label{background:var(--ink);color:white}
.canvas{flex:none;width:100%;overflow:auto;max-height:78vh;margin-top:6px;
border:1px solid var(--rule);overscroll-behavior-inline:contain}
img{display:block;width:100%;height:auto}
.z1:checked~.canvas img{width:150%}
.z2:checked~.canvas img{width:250%}
.preview{margin-top:18px}
.apertures{margin-top:22px;width:100%;table-layout:fixed;border-collapse:collapse;
font-size:14px;line-height:1.45;font-variant-numeric:tabular-nums}
.apertures caption{text-align:left;font-size:17px;font-weight:650;margin-bottom:10px}
.apertures th,.apertures td{border-bottom:1px solid var(--rule);padding:11px 8px;text-align:right}
.apertures th:first-child{text-align:left;width:21%}
.apertures thead th{background:#f1f6f7;color:var(--muted);font-size:13px;font-weight:600}
.apertures thead th:nth-child(3){width:12%}
.apertures thead th:last-child{width:17%}
.apertures small,.apertures .metric,.aperture-note{font-size:13px;color:var(--muted);font-weight:400}
.apertures small{display:block;margin-top:3px}
.apertures .metric{display:none}
.apertures .badge{padding:4px 9px}
.apertures tr{break-inside:avoid}
section .aperture-note{margin-top:10px}
.links{gap:12px 25px;flex-wrap:wrap;margin-top:18px;font-size:14px}
.primary{padding:10px 19px;border-radius:7px;background:var(--green);color:white}
.primary:hover{background:#005b53;text-decoration:none}
@media(max-width:880px),(max-height:520px){
 main{display:block;margin-top:24px}
 aside{position:static;margin-bottom:22px}
 nav{display:flex;gap:8px 18px;flex-wrap:wrap;margin-top:18px;padding:8px 0}
 nav a{font-size:14px;gap:7px;padding:4px 0}
 .scope{display:inline-block;margin:12px 12px 0 0}
 .note{margin-top:10px}
}
@media screen and (max-width:700px),screen and (min-width:881px) and (max-width:1080px){
 .apertures,.apertures caption,.apertures tbody{display:block}
 .apertures thead{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
 .apertures tr{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));align-items:start;
 border-top:1px solid var(--rule);gap:10px 12px;padding:14px 0}
 .apertures tbody{border-bottom:1px solid var(--rule)}
 .apertures th:first-child,.apertures td{display:block;text-align:left;width:auto;padding:0;border:0}
 .apertures td:last-child{grid-area:1/2;text-align:right}
 .apertures .metric{display:block;margin-bottom:2px}
}
@media(max-width:600px){
 .bar{height:auto;flex-wrap:wrap;gap:12px 18px;padding:15px 0;font-size:13px}
 .bar strong{flex-basis:100%}
 .bar label{margin-left:auto}
 h2{font-size:19px}
 #checks dl{grid-template-columns:repeat(2,minmax(0,1fr))}
}
@media print{
 body{background:white;font-size:11pt}
 .sheet{padding:0}
 nav,.bar label,.zoom label,.links,.bar a{display:none}
 main,article{display:block;margin:0}
 aside{position:static;margin:15px 0}
 section{break-inside:avoid;margin-bottom:12px}
 .canvas{max-height:none;overflow:visible}
 .canvas img{width:100%!important}
}
</style></head><body>"""
