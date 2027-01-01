import unittest

from PIL import Image

from gif_grid import grid_layout
from guides import boundary_points, differing_edges, viewport


class GuideTests(unittest.TestCase):
    def test_shared_edges_are_excluded_from_candidate_differences(self):
        single = ((0, 0, 100, 100),)
        pair = ((0, 0, 40, 100), (40, 0, 100, 100))
        self.assertEqual(differing_edges(single, pair), [((40, 0, 40, 100), 1)])
        self.assertEqual(differing_edges(pair, single), [((40, 0, 40, 100), 0)])
        self.assertFalse(differing_edges(pair, pair[::-1]))

    def test_same_count_different_boundaries(self):
        first = ((0, 0, 40, 100), (44, 0, 100, 100))
        second = ((0, 0, 42, 100), (44, 0, 100, 100))
        edges = differing_edges(first, second)
        self.assertEqual(edges[:2], [((40, 0, 40, 100), 0), ((42, 0, 42, 100), 1)])
        self.assertEqual([e for e, _ in edges], [e for e, _ in differing_edges(second, first)])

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

    def test_auto_grid_without_supplied_dimensions(self):
        from evaluate_guides import synthetic
        from guides import detect_grid
        for image, rows, cols, expected in synthetic():
            with self.subTest(rows=rows, cols=cols, expected=expected):
                self.assertEqual(detect_grid(image), (rows, cols, *expected) if expected else None)

    def test_auto_bounds_and_hidden_dividers(self):
        from guides import detect_grid, suggest
        for count in (1, 2, 12, 13):
            image = Image.new('RGB', (86, count*22-2), 'white')
            for r in range(count):
                for c in range(4):
                    image.paste('gray', (22*c, 22*r, 22*c+20, 22*r+20))
            self.assertEqual(detect_grid(image), (count, 4, 0, 2) if count in (2, 12) else None)
        # Two textured bands fail the strict color test, leaving a plausible 2x2.
        image = Image.new('RGB', (86, 86), 'gray')
        image.paste('white', (42, 0, 44, 86))
        image.paste('white', (0, 42, 86, 44))
        for y in (20, 64):
            image.paste('white', (0, y, 86, y+2))
            image.paste('#dddddd', (0, y, 25, y+2))
        self.assertEqual(suggest(image, 2, 2), (0, 2))
        self.assertIsNone(detect_grid(image))
