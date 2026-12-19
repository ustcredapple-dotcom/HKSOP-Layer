"""Projection, occlusion and annotation checks without a CAD runtime."""

import base64
import struct
import unittest
import zlib
from copy import deepcopy
from fractions import Fraction
from xml.etree import ElementTree as ET

from hksop.drawing.plan import raster, render


def plate(width=300, height=200):
    return dict(
        size_mm=[width, height, 12.5],
        pitch_mm=12.5,
        origin_mm=[12.5, 12.5],
        hole_diameter_mm=6,
    )


def part(name="A", x=50, y=50, z=5, color="#008070"):
    return dict(
        id=name,
        label="SL-8",
        color=color,
        anchor_mm=[x + 5, y + 5],
        triangles=[[[x, y, z], [x + 20, y, z], [x, y + 20, z]]],
    )


def read_png(data):
    """Check the generated PNG stream and sample pixels in image coordinates."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    offset = 8
    packed = bytearray()
    while offset < len(data):
        length, tag = struct.unpack_from(">I4s", data, offset)
        chunk = data[offset + 8 : offset + 8 + length]
        crc = struct.unpack_from(">I", data, offset + 8 + length)[0]
        assert crc == zlib.crc32(tag + chunk)
        if tag == b"IHDR":
            width, height = struct.unpack_from(">II", chunk)
        elif tag == b"IDAT":
            packed.extend(chunk)
        offset += 12 + length
    raw = zlib.decompress(packed)
    assert len(raw) == (4 * width + 1) * height

    def pixel(x, y):
        k = (4 * width + 1) * y
        assert raw[k] == 0
        return tuple(raw[k + 1 + 4 * x : k + 5 + 4 * x])

    return pixel


class PlanDrawing(unittest.TestCase):
    def test_depth_per_pixel_not_average_or_input_order(self):
        red = part("R", 0, 0, 0, "#ff0000")
        red["triangles"][0][1][2] = 20
        blue = part("B", 0, 0, 10, "#0000ff")
        for layers in ([red, blue], [blue, red]):
            pixel = read_png(raster(layers, (0, 0, 20, 20), 100, 100))
            self.assertGreater(pixel(25, 90)[2], pixel(25, 90)[0])
            self.assertGreater(pixel(75, 90)[0], pixel(75, 90)[2])
            self.assertEqual(pixel(75, 10)[3], 0)
            self.assertEqual(pixel(25, 90)[3], 255)

    def test_projected_hole_remains_open(self):
        ring = part()
        ring["triangles"] = []
        for a, b, c, d in ((0, 0, 6, 20), (14, 0, 20, 20), (6, 0, 14, 6), (6, 14, 14, 20)):
            p, q, r, s = (a, b, 1), (c, b, 1), (c, d, 1), (a, d, 1)
            ring["triangles"].extend([(p, q, r), (p, s, r)])
        pixel = read_png(raster([ring], (0, 0, 20, 20), 100, 100))
        self.assertEqual(pixel(50, 50)[3], 0)
        for x, y in ((10, 10), (10, 50), (50, 10), (50, 90), (90, 50)):
            self.assertEqual(pixel(x, y)[3], 255)

    def test_board_hides_buried_surfaces_except_inside_drills(self):
        layer = part(x=5, y=5, z=-4)
        data = raster([layer], (5, 5, 25, 25), 200, 200, board=plate())
        pixel = read_png(data)
        self.assertEqual(pixel(75, 125)[3], 255)
        self.assertEqual(pixel(15, 185)[3], 0)

    def test_empty_portrait_and_landscape_boards(self):
        for w, h in ((300, 200), (200, 300)):
            with self.subTest(w=w):
                svg = ET.fromstring(render(plate(w, h), [], []))
                self.assertIsNone(svg.find(".//{*}image"))
                board = svg.find(".//*[@id='breadboard']/{*}rect")
                holes = svg.findall(".//*[@id='holes']/{*}circle")
                self.assertEqual(len(holes), 23 * 15)
                sx = float(board.get("width")) / w
                sy = float(board.get("height")) / h
                self.assertAlmostEqual(sx, sy, places=5)
                self.assertAlmostEqual(float(holes[0].get("r")), sx * 3, places=3)
                left, top = float(board.get("x")), float(board.get("y"))
                for hole, x, y in ((holes[0], 12.5, h - 12.5), (holes[-1], w - 12.5, 12.5)):
                    self.assertAlmostEqual(float(hole.get("cx")), left + sx * x, places=3)
                    self.assertAlmostEqual(float(hole.get("cy")), top + sy * y, places=3)

    def test_world_position_embedded_mesh_and_no_beams(self):
        parts = [part()]
        original = deepcopy(parts)
        drawing = render(plate(), parts, [])
        self.assertEqual(parts, original)
        self.assertEqual(drawing, render(plate(), parts, []))
        svg = ET.fromstring(drawing)
        image = svg.find(".//{*}image")
        board = svg.find(".//*[@id='breadboard']/{*}rect")
        scale = float(board.get("width")) / 300
        self.assertAlmostEqual(float(image.get("x")), float(board.get("x")) + 50 * scale, places=4)
        self.assertAlmostEqual(float(image.get("y")), float(board.get("y")) + 130 * scale, places=4)
        self.assertAlmostEqual(float(image.get("width")), 20 * scale, places=4)
        href = image.get("{http://www.w3.org/1999/xlink}href")
        self.assertTrue(href.startswith("data:image/png;base64,"))
        read_png(base64.b64decode(href.split(",")[1]))

    def test_station_merges_and_tooltip_escapes_detail(self):
        plate_a = dict(part(), label="Model <script> & 'A'")
        cap = part("B", z=30)
        drawing = render(plate(), [plate_a, cap], [])
        svg = ET.fromstring(drawing)
        self.assertFalse(svg.findall(".//{*}script"))
        labels = svg.findall(".//*[@id='callouts']//{*}text")
        self.assertEqual(len(labels), 1)
        self.assertIn("Model <script> & 'A'", "".join(svg.itertext()))
        for entry in (plate_a, cap):
            entry.update(station="M1", title="反射镜 / S5-P")
        cap["anchor_mm"] = [71, 68]
        svg = ET.fromstring(render(plate(), [plate_a, cap], []))
        self.assertEqual([e.text for e in svg.findall(".//*[@id='callouts']//{*}text")], ["M1"])
        self.assertIn("反射镜 / S5-P", "".join(svg.itertext()))

    def test_sloped_and_vertical_beams_and_no_instruments(self):
        parts = []
        points = ((20, 20, 60), (50, 60, 72), (50, 60, 81), (100, 60, 81))
        rays = [
            dict(start_mm=a, end_mm=b, radius_mm=Fraction(1, 2), exclude=[])
            for a, b in zip(points, points[1:])
        ]
        svg = ET.fromstring(render(plate(), parts, rays))
        self.assertIsNone(svg.find(".//{*}image"))
        self.assertIn("60 → 72", "".join(svg.itertext()))
        self.assertIn("51.4198", "".join(svg.itertext()))
        self.assertIsNotNone(svg.find(".//*[@id='beam-2']/{*}circle"))
        tags = svg.findall(".//*[@id='segment-labels']/{*}text")
        self.assertEqual([e.text for e in tags], ["01", "03"])

    def test_invalid_geometry(self):
        for board in (plate(305, 200), dict(plate(), pitch_mm=5), plate(10_000, 10_000)):
            with self.subTest(board=board), self.assertRaises(ValueError):
                render(board, [], [])
        for bad in (dict(part(), triangles=[]), part(color="red"), part(z=float("nan"))):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                render(plate(), [bad], [])
        with self.assertRaises(ValueError):
            raster([], (0, 0, 10, 10), 100_000, 100_000)
