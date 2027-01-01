"""Regression tests for faint separator edges and lookalike photo content."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from evaluate_unified import score, verify_exports
from generate_pairs import pair
from gif_grid import load_image
from guides import _frame_spans, _refine_bands, assess_unified


class GutterRefinementTests(unittest.TestCase):
    def test_previous_auto_errors_in_both_orientations(self):
        with TemporaryDirectory() as root:
            folder = Path(root) / 'examples'
            folder.mkdir()
            for seed, indices in [('controls32', [31, 46]),
                                  ('fresh35', [11, 19, 35, 36, 39, 55, 59])]:
                for index in indices:
                    _, case = pair(folder, seed, index, 'dev', seed == 'fresh35')
                    path = Path(root) / case['file']
                    with load_image(path) as image:
                        for flip in (False, True):
                            with self.subTest(file=path.name, transpose=flip):
                                expected = case['boxes']
                                sample = image
                                if flip:
                                    sample = image.transpose(Image.Transpose.TRANSPOSE)
                                    expected = sorted(((y, x, b, r) for x, y, r, b in expected),
                                                      key=lambda rect: (rect[1], rect[0]))
                                result = score(assess_unified(sample), expected, sample.size)
                                self.assertEqual(result['status'], 'correct')
                                self.assertLessEqual(result['lost_px'], 2)
                                if index == 31 and not flip:
                                    verify_exports(path, image, result['boxes'])

    def setUp(self):
        self.image = Image.new('RGBA', (260, 200), 'navy')
        self.image.paste('gray', (120, 0, 127, 200))
        self.image.paste('gray', (0, 90, 260, 95))
        self.xs = ((0, 120), (120, 260))
        self.ys = ((0, 90), (95, 200))
        self.boxes = [(x, y, r, b) for y, b in self.ys for x, r in self.xs]
        self.seams = [(True, 120, 120, 0, 200), (False, 90, 95, 0, 260)]

    def refined(self):
        return _refine_bands(self.image, self.boxes, self.xs, self.ys, self.seams)

    def test_different_thickness_per_axis(self):
        boxes, xs, ys = self.refined()
        self.assertEqual(xs, ((0, 120), (127, 260)))
        self.assertEqual(ys, self.ys)
        self.assertEqual(boxes[3], (127, 95, 260, 200))

    def test_missing_or_different_perpendicular_color_preserves_photo(self):
        self.image.paste('orange', (0, 90, 260, 95))
        self.assertEqual(self.refined()[0], self.boxes)
        self.seams.pop()
        self.assertEqual(self.refined()[0], self.boxes)

    def test_ambiguous_and_gradual_seams_are_preserved(self):
        self.image.paste('gray', (114, 0, 120, 200))
        self.assertEqual(self.refined()[0], self.boxes)
        self.image.paste('navy', (114, 0, 120, 200))
        for i in range(14):
            self.image.paste((128+5*i,)*3, (120+i, 0, 121+i, 200))
        self.assertEqual(self.refined()[0], self.boxes)

    def test_gradient_matching_frame_color_keeps_all_edges(self):
        for i in range(25):
            self.image.paste((150+i,)*3, (0, i, 260, i+1))
        xs = ((0, 120), (127, 260))
        self.assertEqual(_frame_spans(self.image, xs, self.ys), (xs, self.ys))
