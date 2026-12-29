import unittest

from PIL import Image

from guides import assess_grid, Confidence, detect_measured
from test_measured import sheet


def broken_sheet(length):
    image, _ = sheet((3,), (3,)*5, (0, 0, 0, 0))
    image.paste('black', (48, 0, 51, length))
    return image


class ConfidenceTests(unittest.TestCase):
    def test_high_requires_distinct_boundaries(self):
        image, boxes = sheet((2, 6), (5, 1), (0, 3, 4, 7))
        result = assess_grid(image.convert('RGB'))
        self.assertIs(result.confidence, Confidence.HIGH)
        self.assertEqual(result.grid.layout(image.size, 3, 3).boxes, boxes)
        # A small portion of the content blends into the divider.
        image.paste('#eeeeee', (47, 3, 48, 19))
        result = assess_grid(image)
        self.assertIs(result.confidence, Confidence.REVIEW)
        self.assertIn('경계', result.reason)

    def test_local_breaks_in_both_orientations(self):
        for length, expected in [(0, Confidence.HIGH), (4, Confidence.REVIEW),
                                 (10, Confidence.HOLD)]:
            image = broken_sheet(length)
            for sample in (image, image.transpose(Image.Transpose.TRANSPOSE)):
                with self.subTest(length=length, size=sample.size):
                    result = assess_grid(sample)
                    self.assertIs(result.confidence, expected)
                    self.assertEqual(result.grid is None, expected is Confidence.HOLD)
                    if expected is Confidence.HOLD:
                        self.assertIn('끊겨', result.reason)
                        self.assertIsNone(detect_measured(sample))

    def test_no_grid_or_missing_axis(self):
        image = Image.new('RGBA', (100, 100), 'gray')
        one_axis = image.copy()
        one_axis.paste('white', (49, 0, 51, 100))
        for sample in (image, one_axis):
            result = assess_grid(sample)
            self.assertIs(result.confidence, Confidence.HOLD)
            self.assertIsNone(result.grid)

    def test_transparent_break(self):
        image = broken_sheet(0)
        image.paste((255, 255, 255, 0), (48, 0, 51, 11))
        self.assertIs(assess_grid(image).confidence, Confidence.HOLD)
