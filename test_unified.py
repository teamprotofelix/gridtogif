"""Controlled photo-like seams and counterexamples for automatic selection."""
import unittest

from PIL import Image

from gif_grid import Collage, MeasuredGrid
from guides import Confidence, assess_unified
from test_collage import BOXES, collage
from test_confidence import broken_sheet


def scenes(boxes):
    im = Image.new('RGB', (360, 360))
    for box, color in zip(boxes, [(150, 0, 0), (0, 150, 0), (0, 0, 150), (150, 150, 0)]):
        x, y, r, b = box
        tile = Image.new('RGB', (r-x, b-y))
        tile.putdata([tuple(c+round(90*i/(r-x)) for c in color)
                      for j in range(b-y) for i in range(r-x)])
        im.paste(tile, box)
    return im


class UnifiedTests(unittest.TestCase):
    def test_one_pixel_borders_on_small_tiles(self):
        from test_measured import sheet
        image, boxes = sheet((1,), (1,), (1, 1, 1, 1), (6, 6))
        result = assess_unified(image)
        self.assertIs(result.confidence, Confidence.HIGH)
        self.assertEqual(result.grid.layout(image.size, 2, 2).boxes, boxes)

    def test_no_gap_and_offset_midpoint(self):
        boxes = tuple((x, y, r, b) for y, b in [(0, 179), (179, 360)]
                      for x, r in [(0, 180), (180, 360)])
        im = scenes(boxes)
        result = assess_unified(im)
        self.assertIs(result.confidence, Confidence.HIGH)
        self.assertIsInstance(result.grid, MeasuredGrid)
        self.assertIsNone(result.grid.uniform())
        self.assertEqual(result.grid.layout(im.size, 2, 2).boxes, boxes)

    def test_t_junction_and_transpose(self):
        boxes = ((0, 0, 170, 360), (170, 0, 360, 152), (170, 152, 360, 360))
        im = scenes(boxes)
        for sample, expected in [(im, boxes), (im.transpose(Image.Transpose.TRANSPOSE),
                                               tuple((y, x, b, r) for x, y, r, b in boxes))]:
            result = assess_unified(sample)
            self.assertIs(result.confidence, Confidence.HIGH)
            self.assertIsInstance(result.grid, Collage)
            self.assertEqual(result.grid.boxes, expected)

    def test_unambiguous_mask(self):
        self.assertEqual(assess_unified(collage()).grid.boxes, BOXES)

    def test_no_promotion_of_broken_grid_or_horizon(self):
        for length, level in [(4, Confidence.REVIEW), (10, Confidence.HOLD)]:
            self.assertIs(assess_unified(broken_sheet(length)).confidence, level)
        horizon = scenes([(0, 0, 360, 180), (0, 180, 360, 360)])
        self.assertIsNot(assess_unified(horizon).confidence, Confidence.HIGH)
