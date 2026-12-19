"""The overview thumbnail should use the same geometry as the interactive view."""

import struct
import unittest
import zlib
from copy import deepcopy

from hksop.drawing.preview import render


def plate(name, color, x, y, z, w, h):
    a, b, c, d = (x, y, z), (x + w, y, z), (x + w, y + h, z), (x, y + h, z)
    return dict(id=name, color=color, triangles=[[a, b, c], [a, c, d]])


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.board = dict(
            size_mm=[100, 75, 10], origin_mm=[12.5, 12.5], pitch_mm=12.5, hole_diameter_mm=6
        )
        self.parts = [
            plate("BOARD", "#aaccee", 0, 0, 0, 100, 75),
            plate("Holder", "#285c70", 12, 20, 25, 22, 22),
        ]
        self.beam = dict(id="beam", start_mm=[20, 30, 10], end_mm=[75, 30, 10], radius_mm=1)

    def test_transparent_borders_and_visible_beam(self):
        before = deepcopy((self.board, self.parts, self.beam))
        png = render(self.board, self.parts, [self.beam])
        self.assertEqual(before, (self.board, self.parts, self.beam))
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        w, h, depth, mode = struct.unpack_from(">IIBB", png, 16)
        self.assertEqual((depth, mode), (8, 6))
        self.assertTrue(w > h > 0)
        self.assertLessEqual(max(w, h), 1281)
        data = bytearray()
        offset = 8
        while offset < len(png):
            length, name = struct.unpack_from(">I4s", png, offset)
            if name == b"IDAT":
                data.extend(png[offset + 8 : offset + 8 + length])
            offset += length + 12
        pixels = zlib.decompress(data)
        stride = 4 * w + 1
        self.assertEqual(len(pixels), stride * h)
        self.assertFalse(any(pixels[:stride] + pixels[-stride:]))
        self.assertFalse(any(pixels[4::stride] + pixels[stride - 1 :: stride]))
        self.assertTrue(
            any(
                pixels[i] > 150
                and pixels[i + 1] < 110
                and pixels[i + 2] < 80
                and pixels[i + 3] == 255
                for y in range(h)
                for i in range(stride * y + 1, stride * (y + 1), 4)
            )
        )

    def test_board_occludes_buried_beam_and_mesh_order_is_irrelevant(self):
        hidden = dict(self.beam, start_mm=[20, 30, -3], end_mm=[75, 30, -3])
        self.assertEqual(
            render(self.board, self.parts, []), render(self.board, self.parts[::-1], [hidden])
        )

    def test_invalid_geometry_is_rejected(self):
        with self.assertRaises(ValueError):
            render(self.board, self.parts[1:], [])
        for change in (dict(radius_mm=-1), dict(start_mm=[0, 0, float("nan")])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                render(self.board, self.parts, [dict(self.beam, **change)])
