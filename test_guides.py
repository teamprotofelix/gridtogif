import unittest

from PIL import Image

from gif_grid import grid_layout
from guides import boundary_points, viewport


class GuideTests(unittest.TestCase):
    def test_boundary_points_include_outer_and_inner(self):
        layout = grid_layout(316, 256, 3, 3, 5, 3)
        points = boundary_points(layout)
        self.assertEqual(points[0], (5, 5))
        self.assertIn((108, 88), points)
        self.assertIn((311, 251), points)

    def test_native_pixels_mask_and_remainder(self):
        image = Image.new('RGBA', (32, 24), (55, 85, 20, 255))
        layout = grid_layout(*image.size, 2, 2, 1, 3)
        image.putpixel((13, 9), (0, 0, 255, 255))
        raw = viewport(image, layout, (12, 8, 20, 16), False)
        overlay = viewport(image, layout, (12, 8, 20, 16), True)
        self.assertEqual(raw.size, (8, 8))
        self.assertEqual(overlay.getpixel((1, 1)), (0, 0, 255, 255))
        self.assertNotEqual(overlay.getpixel((2, 0)), raw.getpixel((2, 0)))
        self.assertNotEqual(overlay.getpixel((0, 2)), raw.getpixel((0, 2)))
        edge = viewport(image, layout, (28, 0, 32, 10), True)
        self.assertNotEqual(edge.getpixel((2, 2)), image.getpixel((30, 2)))
        self.assertEqual(edge.getpixel((1, 2)), image.getpixel((29, 2)))

    def test_synthetic_gate(self):
        from evaluate_guides import evaluate, synthetic
        total, offers, hits, negatives, false = evaluate(synthetic())
        self.assertGreaterEqual(total, 60)
        self.assertGreaterEqual(offers, (total-negatives)//2)
        self.assertGreaterEqual(hits / offers, .95)
        self.assertEqual(false, 0)

    def test_uncertain_and_nonmatching_patterns(self):
        from guides import suggest
        from PIL import ImageDraw
        image = Image.new('RGB', (300, 300), 'gray')
        self.assertIsNone(suggest(image, 3, 3))
        draw = ImageDraw.Draw(image)
        for x in (100, 200):
            draw.line((x, 0, x, 299), 'white', width=3)
        self.assertIsNone(suggest(image, 3, 3))
        for y in (100, 200):
            draw.line((0, y, 299, y), 'white', width=3)
        self.assertIsNone(suggest(image, 4, 4))
        self.assertIsNone(suggest(image, 1, 3))
        self.assertEqual(suggest(image, 3, 3), (0, 3))
