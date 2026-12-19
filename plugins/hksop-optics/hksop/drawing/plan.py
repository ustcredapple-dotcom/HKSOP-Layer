"""Orthographic STEP assembly plans. All input coordinates are millimetres.

The instrument layer uses a depth buffer. Dimensions, drill centres, optical
paths and callouts remain vector geometry in the same XY coordinate system.
"""

import re
import struct
import sys
import zlib
from array import array
from base64 import b64encode
from html import escape
from math import ceil, cos, dist, floor, hypot, isfinite, log10, pi, sin, sqrt
from numbers import Real
from unicodedata import east_asian_width

__all__ = ["raster", "render"]

_INK = "#163249"
_MUTED = "#526d80"
_TEAL = "#007d79"
_RULE = "#c5d4dd"
_RAY = "#ed5127"
_WHITE = "#ffffff"


def _values(v, n):
    if len(v) != n or not all(isinstance(x, Real) and not isinstance(x, bool) for x in v):
        raise ValueError(f"expected {n} coordinates")
    point = tuple(map(float, v))
    if not all(map(isfinite, point)):
        raise ValueError("nonfinite dimension")
    return point


def _name(value):
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError("expected a printable station name")
    return value


def _color(value):
    if not isinstance(value, str) or not re.fullmatch("#[0-9a-fA-F]{6}", value):
        raise ValueError("expected an RGB colour in #rrggbb form")
    return bytes.fromhex(value[1:])


def _png(width, height, pixels):
    """Lossless RGBA. Stream scanlines to avoid a second full-size frame."""

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    if sys.byteorder != "little":
        pixels.byteswap()
    data = memoryview(pixels).cast("B")
    row = width * 4
    stream = zlib.compressobj(5)
    packed = bytearray()
    for offset in range(0, len(data), row):
        packed.extend(stream.compress(b"\x00"))
        packed.extend(stream.compress(data[offset : offset + row]))
    packed.extend(stream.flush())
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", bytes(packed))
        + chunk(b"IEND", b"")
    )


def _metal(rgb, nx, ny):
    """Light the visible side, irrespective of the STEP face winding."""
    nz = 1 / sqrt(nx * nx + ny * ny + 1)
    nx, ny = nx * nz, ny * nz
    direct = max(0, -0.48 * nx + 0.52 * ny + 0.70 * nz)
    gloss = max(0, -0.26 * nx + 0.28 * ny + 0.924 * nz) ** 36
    gain = 0.44 + 0.69 * direct + 0.15 * max(0, nx)
    channels = [min(255, round(c * gain + 74 * gloss)) for c in rgb]
    return int.from_bytes(bytes([*channels, 255]), "little")


def raster(parts, bounds_mm, width_px, height_px, *, board=None):
    """Render a transparent orthographic PNG from camera-space triangles.

    X points right, Y up, Z towards the viewer. bounds_mm = (x0,y0,x1,y1).
    For an axonometric view rotate the vertices into camera space first. Use
    the same pixels per mm on both axes to avoid changing proportions. Only
    pass board for a top view, to hide buried parts outside the drill holes.
    """
    x0, y0, x1, y1 = _values(bounds_mm, 4)
    w, h = width_px, height_px
    if x0 >= x1 or y0 >= y1 or any(type(n) is not int or n <= 0 for n in (w, h)):
        raise ValueError("invalid viewport")
    if w * h > 24_000_000:
        raise ValueError("raster exceeds 24 megapixels")
    sx, sy = w / (x1 - x0), h / (y1 - y0)
    if board is not None:
        bw, bh, _, ox, oy, pitch, d, nx, ny = _board(board)
    depth = array("d", [-float("inf")]) * (w * h)
    pixels = array("I", [0]) * (w * h)
    first, last = [w] * h, [-1] * h
    for part in parts:
        rgb = _color(part["color"])
        for a, b, c in part["triangles"]:
            # Integer coordinates sample the pixel centres. Sort by world Y
            # once, then scan two trapezoids sharing the longest vertical edge.
            if a[1] < b[1]:
                a, b = b, a
            if b[1] < c[1]:
                b, c = c, b
            if a[1] < b[1]:
                a, b = b, a
            ax, ay, az = map(float, a)
            bx, by, bz = map(float, b)
            cx, cy, cz = map(float, c)
            if not all(map(isfinite, (ax, ay, az, bx, by, bz, cx, cy, cz))):
                raise ValueError("nonfinite triangle coordinate")
            ay, by, cy = (y1 - ay) * sy - 0.5, (y1 - by) * sy - 0.5, (y1 - cy) * sy - 0.5
            start, end = max(0, ceil(ay - 1e-8)), min(h - 1, floor(cy + 1e-8))
            if start > end or cy == ay:
                continue
            ax, bx, cx = (ax - x0) * sx - 0.5, (bx - x0) * sx - 0.5, (cx - x0) * sx - 0.5
            area = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)
            if abs(area) < 1e-10:
                continue
            zx = ((bz - az) * (cy - ay) - (cz - az) * (by - ay)) / area
            zy = ((bx - ax) * (cz - az) - (cx - ax) * (bz - az)) / area
            color = _metal(rgb, -zx * sx, zy * sy)
            long = (cx - ax) / (cy - ay)
            upper = (bx - ax) / (by - ay) if by > ay else 0
            lower = (cx - bx) / (cy - by) if cy > by else 0
            for row in range(start, end + 1):
                left = ax + (row - ay) * long
                if row < by or by == cy:
                    right = ax + (row - ay) * upper
                else:
                    right = bx + (row - by) * lower
                if right < left:
                    left, right = right, left
                lo, hi = max(0, ceil(left - 1e-8)), min(w - 1, floor(right + 1e-8))
                if lo > hi:
                    continue
                first[row] = min(lo, first[row])
                last[row] = max(hi, last[row])
                z = az + (lo - ax) * zx + (row - ay) * zy
                for i in range(row * w + lo, row * w + hi + 1):
                    if z > depth[i]:
                        pixels[i] = color
                        depth[i] = z
                    z += zx

    # A fine contour along actual depth discontinuities, never tessellation edges.
    threshold = max(0.35, 2 / min(sx, sy))
    reach = max(2, round(min(sx, sy) * 1.2))
    stride = reach * w
    for row in range(h):
        for col in range(first[row], last[row] + 1):
            i = row * w + col
            if not pixels[i]:
                continue
            if board is not None and depth[i] < -1e-8:
                x, y = x0 + (col + 0.5) / sx, y1 - (row + 0.5) / sy
                if 0 <= x <= bw and 0 <= y <= bh:
                    a, b = round((x - ox) / pitch), round((y - oy) / pitch)
                    visible = (
                        0 <= a < nx
                        and 0 <= b < ny
                        and hypot(x - ox - a * pitch, y - oy - b * pitch) <= d / 2
                    )
                    if not visible:
                        pixels[i] = 0
                        continue
            z = depth[i] - threshold
            if (
                (col > 0 and depth[i - 1] < z)
                or (col < w - 1 and depth[i + 1] < z)
                or (row > 0 and depth[i - w] < z)
                or (row < h - 1 and depth[i + w] < z)
            ):
                pixels[i] = 0xFF000000 | ((pixels[i] & 0xFEFEFE) >> 1)
            elif board is not None:
                # Shade recesses and lift the upper faces. Test the neighbouring
                # depth samples in world units to keep the effect scale invariant.
                gain = 0.82 + min(0.34, max(0, depth[i]) * 0.0055)
                above = depth[i] + threshold
                gain -= 0.14 * (col >= reach and depth[i - reach] > above)
                gain -= 0.14 * (row >= reach and depth[i - stride] > above)
                gain -= 0.07 * (col + reach < w and depth[i + reach] > above)
                gain -= 0.07 * (row + reach < h and depth[i + stride] > above)
                rgba = pixels[i]
                r = min(255, round((rgba & 255) * gain))
                g = min(255, round(((rgba >> 8) & 255) * gain))
                b = min(255, round(((rgba >> 16) & 255) * gain))
                pixels[i] = 0xFF000000 | (b << 16) | (g << 8) | r
    return _png(w, h, pixels)


def _fmt(v):
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s == "-0" else s


def _width(text):
    return sum(1 if east_asian_width(c) in ("F", "W") else 0.63 for c in text)


class _Sheet:
    def __init__(self, w, h):
        self.rows = [
            '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'viewBox="0 0 {w} {h}" width="{w}" height="{h}" fill="{_INK}" '
            'font-family="Arial, PingFang SC, Microsoft YaHei, Noto Sans CJK SC, sans-serif">',
            "<title>HKSOP Layer · 光路俯视图</title>",
            "<desc>XY orthographic plan. Origin at the lower left, +Z towards the viewer.</desc>",
            '<defs><linearGradient id="plate" x2="0.28" y2="1">'
            '<stop stop-color="#f6fafc"/><stop offset="1" stop-color="#e3ebf0"/>'
            '</linearGradient><linearGradient id="bore" x2="0" y2="1">'
            '<stop stop-color="#91a6b6"/><stop offset=".25" stop-color="#b2c3cf"/>'
            '<stop offset="1" stop-color="#d3dfe7"/></linearGradient></defs>',
        ]
        self.rect(0, 0, w, h, _WHITE)

    def add(self, line):
        self.rows.append(line)

    def text(self, x, y, text, size, color=_INK, weight=400, align="start", limit=None):
        text = str(text)
        fit = ""
        if limit is not None and _width(text) * size > limit:
            fit = f' textLength="{limit}" lengthAdjust="spacingAndGlyphs"'
        self.add(
            f'<text x="{x:.3f}" y="{y + size * 0.34:.3f}" font-size="{size}" '
            f'font-weight="{weight}" text-anchor="{align}" fill="{color}"{fit}>'
            f"{escape(text)}</text>"
        )

    def rect(self, x, y, w, h, color, stroke="none", radius=0):
        self.add(
            f'<rect x="{x:.4f}" y="{y:.4f}" width="{w:.4f}" height="{h:.4f}" '
            f'fill="{color}" stroke="{stroke}" rx="{radius}"/>'
        )

    def line(self, x, y, u, v, color=_RULE, width=1):
        self.add(
            f'<path d="M{x:.4f} {y:.4f} L{u:.4f} {v:.4f}" fill="none" '
            f'stroke="{color}" stroke-width="{width:.4f}"/>'
        )

    def circle(self, x, y, r, color, stroke="none", width=1):
        self.add(
            f'<circle cx="{x:.4f}" cy="{y:.4f}" r="{r:.4f}" fill="{color}" '
            f'stroke="{stroke}" stroke-width="{width}"/>'
        )

    def arrow(self, x, y, ux, uy, size, color):
        x1, y1 = x - size * ux, y - size * uy
        a, b = 0.36 * size * uy, 0.36 * size * ux
        self.add(
            f'<path d="M{x:.4f} {y:.4f} L{x1 - a:.4f} {y1 + b:.4f} '
            f'L{x1 + a:.4f} {y1 - b:.4f} Z" fill="{color}"/>'
        )


def _board(spec):
    w, h, t = _values(spec["size_mm"], 3)
    ox, oy = _values(spec["origin_mm"], 2)
    pitch, diameter = _values([spec["pitch_mm"], spec["hole_diameter_mm"]], 2)
    if min(w, h, t, diameter) <= 0 or min(2 * ox, 2 * oy, pitch) <= diameter:
        raise ValueError("holes must be separate and interior")

    def count(size, offset):
        span = (size - 2 * offset) / pitch
        if not isfinite(span) or span < 0 or abs(span - round(span)) > 1e-8:
            raise ValueError("board grid must have equal opposing edge margins")
        return round(span) + 1

    nx, ny = count(w, ox), count(h, oy)
    if nx * ny > 10_000:
        raise ValueError("board exceeds 10,000 holes")
    return w, h, t, ox, oy, pitch, diameter, nx, ny


def _stations(parts):
    groups, boxes = {}, []
    for part in parts:
        key = _name(part["id"])
        label = _name(part["label"])
        anchor = _values(part["anchor_mm"], 2)
        station = part.get("station") or anchor
        title = _name(part.get("title") or label)
        tag = _name(station) if isinstance(station, str) else key
        if station not in groups:
            groups[station] = (tag, title, anchor, [])
        groups[station][3].append(f"{key}  ·  {label}")
        # Bounds reserve blank space for callouts. Only triangles are drawn.
        vertices = [p for face in part["triangles"] for p in face]
        if not vertices:
            raise ValueError("missing STEP triangles at " + key)
        xs = [p[0] for p in vertices]
        ys = [p[1] for p in vertices]
        boxes.append(_values([min(xs), min(ys), max(xs), max(ys)], 4))
    return list(groups.values()), boxes


def _plate(sheet, board, xy, scale, frame):
    w, h, _, ox, oy, pitch, d, nx, ny = board
    x, y = xy(0, h)
    u, v = xy(w, 0)
    sheet.add('<g id="breadboard">')
    sheet.rect(x, y, u - x, v - y, "url(#plate)", _MUTED)
    sheet.add(f'<g id="holes" data-columns="{nx}" data-rows="{ny}">')
    for i in range(nx):
        for j in range(ny):
            a, b = xy(ox + i * pitch, oy + j * pitch)
            sheet.circle(a, b, d * scale / 2, "url(#bore)", "#d3dfe6", 0.6)
    sheet.add("</g></g>")
    # Dimension lines are outside the mesh bounds, including overhanging solids.
    left, t, _, bottom = frame
    dim_y, dim_x = t - 39, left - 43
    sheet.add('<g id="dimensions">')
    for i in (x, u):
        sheet.line(i, y - 6, i, dim_y - 10)
    for j in (y, v):
        sheet.line(x - 6, j, dim_x - 10, j)
    sheet.line(x, dim_y, u, dim_y, _MUTED)
    sheet.line(dim_x, y, dim_x, v, _MUTED)
    for px, py, dx, dy in (
        (x, dim_y, -1, 0),
        (u, dim_y, 1, 0),
        (dim_x, y, 0, -1),
        (dim_x, v, 0, 1),
    ):
        sheet.arrow(px, py, dx, dy, 9, _MUTED)
    for length, midpoint, angle in (
        (w, ((x + u) / 2, dim_y), 0),
        (h, (dim_x, (y + v) / 2), -90),
    ):
        text = _fmt(length)
        width = max(60, len(text) * 12 + 18)
        sheet.add(f'<g transform="translate({midpoint[0]} {midpoint[1]}) rotate({angle})">')
        sheet.rect(-width / 2, -12, width, 24, _WHITE)
        sheet.text(0, 0, text, 17, _INK, 600, "middle")
        sheet.add("</g>")

    # The rulers carry absolute X and Y coordinates.
    step = _nice(85 / scale)
    for k in range(floor(w / step + 1e-8) + 1):
        tick = xy(step * k, 0)[0]
        sheet.line(tick, v + 1, tick, bottom + 8, _MUTED)
        sheet.text(tick, bottom + 24, _fmt(k * step), 14, _MUTED, 400, "middle")
    for k in range(1, floor(h / step + 1e-8) + 1):
        tick = xy(0, step * k)[1]
        sheet.line(u + 1, tick, frame[2] + 8, tick, _MUTED)
        sheet.text(frame[2] + 15, tick, _fmt(k * step), 14, _MUTED, limit=47)
    sheet.text(u + 20, bottom + 24, "+X", 15, _TEAL, 700)
    sheet.text(dim_x, dim_y, "+Y", 15, _TEAL, 700, "middle")
    sheet.add("</g>")


def _nice(target):
    base = 10 ** floor(log10(target))
    return next(i * base for i in (1, 2, 2.5, 5, 10) if i * base >= target)


def _beam(sheet, start, end, radius, xy, scale, index):
    x, y = xy(*start[:2])
    u, v = xy(*end[:2])
    length = hypot(u - x, v - y)
    sheet.add(
        f'<g id="beam-{index}" data-height-start="{start[2]}" data-height-end="{end[2]}">'
        f"<title>光段 {index:02} · 光高 {_fmt(start[2])} → {_fmt(end[2])} mm"
        f" · 长 {_fmt(dist(start, end))} mm · 半径 {_fmt(radius)} mm</title>"
    )
    if length < 1e-7:
        sheet.circle(x, y, 10, _WHITE, _RAY, 3)
        if end[2] > start[2]:
            sheet.circle(x, y, 4, _RAY)
        else:
            for d in (-5, 5):
                sheet.line(x - 5, y - d, x + 5, y + d, _RAY, 2.5)
    else:
        dx, dy = (u - x) / length, (v - y) / length
        size = min(19, 0.25 * length)
        ax, ay = x + 0.64 * (u - x), y + 0.64 * (v - y)
        if 2 * radius * scale > 3:
            sheet.add('<g opacity=".24">')
            sheet.line(x, y, u, v, _RAY, 2 * radius * scale)
            sheet.add("</g>")
        sheet.line(x, y, u, v, _WHITE, 5.8)
        sheet.arrow(ax + 3 * dx, ay + 3 * dy, dx, dy, size + 5, _WHITE)
        sheet.line(x, y, u, v, _RAY, 3.4)
        sheet.arrow(ax, ay, dx, dy, size, _RAY)
        for px, py in ((x, y), (u, v)):
            sheet.circle(px, py, 4.5, _WHITE, _RAY, 2.8)
    sheet.add("</g>")


def _distance(x, y, segment):
    a, b, c, d = segment
    dx, dy = c - a, d - b
    t = min(1, max(0, ((x - a) * dx + (y - b) * dy) / (dx * dx + dy * dy or 1)))
    return hypot(x - (a + t * dx), y - (b + t * dy))


def _callouts(sheet, stations, boxes, segments, xy, frame):
    left, top, right, bottom = frame
    avoided = [(xy(a, d), xy(c, b)) for a, b, c, d in boxes]
    leaders, labels = [], []
    for tag, title, anchor, detail in stations:
        x, y = xy(*anchor)
        w = min(70, max(23, _width(tag) * 8 + 10))
        # Try short leaders first, with a preference for upper diagonals.
        chosen = None
        for radius in range(46, int(hypot(right - left, bottom - top)) + 60, 14):
            for k in (1, 3, -1, -3, 2, -2, 0, 4):
                u, v = x + radius * cos(k * pi / 4), y - radius * sin(k * pi / 4)
                if not (left + w <= u <= right - w and top + 17 <= v <= bottom - 17):
                    continue
                if any(
                    a - w - 7 < u < c + w + 7 and b - 23 < v < d + 23 for (a, b), (c, d) in avoided
                ):
                    continue
                if any(_distance(u, v, seg) < w + 10 for seg in segments + leaders):
                    continue
                chosen = u, v
                break
            if chosen:
                break
        if chosen is None:
            # Packed assemblies may leave no empty area. The schedule still
            # carries the exact ID and location, without obscuring the geometry.
            continue
        u, v = chosen
        avoided.append(((u - w, v - 16), (u + w, v + 16)))
        leaders.append((x, y, u, v))
        labels.append((u, v, w, tag, title, detail))

    sheet.add('<g id="callouts">')
    for x, y, u, v in leaders:
        sheet.line(x, y, u, v, _WHITE, 3.5)
        sheet.line(x, y, u, v, _INK, 1.6)
        sheet.circle(x, y, 3.5, _INK, _WHITE, 1.5)
    for u, v, w, tag, title, detail in labels:
        sheet.add(f"<g><title>{escape(title)}&#10;{escape(chr(10).join(detail))}</title>")
        sheet.rect(u - w, v - 15, 2 * w, 30, _INK, _WHITE, 5)
        sheet.text(u, v, tag, 16, _WHITE, 700, "middle", 2 * w - 9)
        sheet.add("</g>")
    sheet.add("</g>")

    sheet.add('<g id="segment-labels">')
    for index, (x, y, u, v) in enumerate(segments, 1):
        length = hypot(u - x, v - y)
        if length < 60:
            continue
        dx, dy = (u - x) / length, (v - y) / length
        for side, fraction in ((1, 0.45), (-1, 0.45), (1, 0.7), (-1, 0.7)):
            a = x + (u - x) * fraction + 27 * dy * side
            b = y + (v - y) * fraction - 27 * dx * side
            if not (left + 18 <= a <= right - 18 and top + 15 <= b <= bottom - 15):
                continue
            if any(
                left - 20 < a < right + 20 and t - 15 < b < s + 15
                for (left, t), (right, s) in avoided
            ):
                continue
            if any(_distance(a, b, seg) < 22 for seg in segments + leaders):
                continue
            sheet.rect(a - 15, b - 11, 30, 22, _WHITE, "#f7c4af", 5)
            sheet.text(a, b, f"{index:02}", 14, _RAY, 700, "middle", 26)
            avoided.append(((a - 15, b - 11), (a + 15, b + 11)))
            break
    sheet.add("</g>")


def _schedule(sheet, x, y, board, stations, beams):
    w, h, t, ox, oy, pitch, d, nx, ny = board

    def heading(caption, value):
        sheet.text(x, y, caption, 21, _INK, 700)
        sheet.text(x + 396, y, value, 15, _TEAL, 700, "end")
        sheet.line(x, y + 22, x + 396, y + 22, _INK, 1.6)

    sheet.add('<g id="schedule">')
    heading("面包板", "BOARD")
    for name, value in (
        ("长 × 宽 × 厚", " × ".join(map(_fmt, (w, h, t)))),
        ("孔阵列", f"{nx} × {ny}    /    Ø {_fmt(d)}"),
        ("孔距", _fmt(pitch)),
        ("首孔中心   X, Y", f"{_fmt(ox)},  {_fmt(oy)}"),
    ):
        y += 39
        sheet.text(x, y + 7, name, 17, _MUTED)
        sheet.text(x + 396, y + 7, value, 18, _INK, 600, "end", 240)
    y += 74
    heading("器件与位置", f"{len(stations):02}   STATION" + ("S" if len(stations) != 1 else ""))
    if not stations:
        sheet.text(x, y + 51, "未放置器件", 17, _MUTED)
        y += 51
    for tag, title, (ax, ay), details in stations:
        y += 72
        sheet.add(f"<g><title>{escape(chr(10).join(details))}</title>")
        sheet.rect(x, y - 28, 62, 32, "#e2f2f0", radius=5)
        sheet.text(x + 31, y - 12, tag, 16, _TEAL, 700, "middle", 54)
        sheet.text(x + 78, y - 12, title, 18, _INK, 600, limit=317)
        sheet.text(x + 78, y + 14, f"X   {_fmt(ax)}       Y   {_fmt(ay)}", 16, _MUTED)
        sheet.line(x, y + 36, x + 396, y + 36)
        sheet.add("</g>")
    y += 90
    heading("光路", f"{len(beams):02}   SEGMENT" + ("S" if len(beams) != 1 else ""))
    if beams:
        y += 49
        for dx, text in ((0, "段"), (62, "光高 Z"), (309, "空间长度")):
            sheet.text(x + dx, y, text, 15, _MUTED, 500)
        for i, (a, b, _) in enumerate(beams, 1):
            y += 38
            height = _fmt(a[2]) if a[2] == b[2] else f"{_fmt(a[2])} → {_fmt(b[2])}"
            sheet.text(x, y, f"{i:02}", 16, _RAY, 700)
            sheet.text(x + 62, y, height, 17, _INK, limit=213)
            sheet.text(x + 396, y, _fmt(dist(a, b)), 17, _INK, 500, "end", 104)
        sheet.line(x, y + 24, x + 396, y + 24)
        sheet.text(x, y + 51, "各段长度合计", 16, _MUTED)
        length = sum(dist(a, b) for a, b, _ in beams)
        sheet.text(x + 396, y + 51, _fmt(length) + " mm", 18, _INK, 700, "end")
    else:
        sheet.text(x, y + 51, "未定义光段", 17, _MUTED)
    sheet.add("</g>")


def render(board: dict, parts: list[dict], beams: list[dict]) -> str:
    """Make a standalone top view, using the supplied world-coordinate meshes."""
    plate = _board(board)
    w, h = plate[:2]
    stations, boxes = _stations(parts)
    rays = []
    for beam in beams:
        a, b = (_values(beam[k], 3) for k in ("start_mm", "end_mm"))
        (r,) = _values([beam["radius_mm"]], 1)
        if r < 0 or a == b:
            raise ValueError("invalid beam radius or zero length")
        rays.append((a, b, r))

    corners = [(0, 0), (w, h)]
    corners.extend(q for box in boxes for q in (box[:2], box[2:]))
    corners.extend(q[:2] for a, b, _ in rays for q in (a, b))
    xs, ys = zip(*corners, strict=True)
    xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
    scale = min(1090 / (xmax - xmin), 930 / (ymax - ymin))
    span, rise = scale * (xmax - xmin), scale * (ymax - ymin)
    column = max(600, ceil(span))
    width = column + 668
    table_end = 612 + (72 * len(stations) or 51) + (49 + 38 * len(rays) if rays else 0)
    height = max(ceil(rise + 310), table_end + 115)
    left, top = 110 + (column - span) / 2, (height - rise + 60) / 2

    def xy(x, y):
        return left + (x - xmin) * scale, top + (ymax - y) * scale

    frame = left, top, left + span, top + rise
    sheet = _Sheet(width, height)
    sheet.rect(45, 32, 7, 46, _TEAL)
    sheet.text(72, 54, "光路俯视图", 33, _INK, 700)
    sheet.text(276, 57, "HKSOP   /   LAYER", 18, _TEAL, 700)
    sheet.text(width - 45, 56, "正交投影     XY     /     单位  mm", 18, _MUTED, 500, "end")
    sheet.line(45, 105, width - 45, 105, _INK, 1.6)
    sheet.line(width - 478, 142, width - 478, height - 107)
    _plate(sheet, plate, xy, scale, frame)

    if parts:
        # Crop the transparent layer to the mesh. Unit aspect is restored
        # exactly by its physical SVG dimensions, independent of pixel rounding.
        x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
        x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
        dx, dy = (x1 - x0) * scale, (y1 - y0) * scale
        image = raster(parts, (x0, y0, x1, y1), ceil(2.4 * dx), ceil(2.4 * dy), board=board)
        px, py = xy(x0, y1)
        sheet.add(
            f'<image id="step-projection" x="{px:.5f}" y="{py:.5f}" '
            f'width="{dx:.5f}" height="{dy:.5f}" preserveAspectRatio="none" '
            f'xlink:href="data:image/png;base64,{b64encode(image).decode("ascii")}"/>'
        )

    _callouts(
        sheet,
        stations,
        boxes,
        [(*xy(*a[:2]), *xy(*b[:2])) for a, b, _ in rays],
        xy,
        frame,
    )
    for i, (a, b, r) in enumerate(rays, 1):
        _beam(sheet, a, b, r, xy, scale, i)
    _schedule(sheet, width - 441, 153, plate, stations, rays)
    sheet.line(45, height - 74, width - 45, height - 74, _INK)
    length = _nice(80 / scale)
    x, y = 45, height - 39
    for i in range(4):
        sheet.rect(
            x + i * length * scale / 4,
            y - 4,
            length * scale / 4,
            8,
            _INK if i % 2 == 0 else _WHITE,
            _INK,
        )
    sheet.text(x + length * scale + 14, y, _fmt(length) + " mm", 16, _INK, 600)
    if beams:
        sheet.line(350, y, 401, y, _RAY, 3)
        sheet.arrow(402, y, 1, 0, 16, _RAY)
        sheet.text(418, y, "光束传播方向", 16, _MUTED)
    sheet.text(width - 45, y, "板面 Z = 0     /     仅供装配复核", 16, _MUTED, 500, "end")
    sheet.add("</svg>")
    return "\n".join(sheet.rows)
