"""Conservative second pass for sheets with a separator counted as a panel."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from evaluate_unified import score, verify_exports
from generate_pairs import pair
from gif_grid import Collage, load_image
from guides import Assessment, Confidence, _retry_held, assess_unified
from test_confidence import broken_sheet
from test_unified import scenes


class HeldRetryTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'examples').mkdir()

    def example(self, index, view=False):
        cases = list(pair(self.root / 'examples', 'fresh35', index, 'dev', True))
        case = cases[0 if view else 1]
        return self.root / case['file'], case['boxes']

    def test_recovers_held_jpegs_on_original_coordinates(self):
        for index in (7, 26, 30, 34, 54):
            path, expected = self.example(index)
            with self.subTest(index=index), load_image(path) as image:
                trace = []
                result = assess_unified(image, trace=trace)
                stages = dict(trace)
                self.assertIs(stages['scene'].confidence, Confidence.HOLD)
                self.assertIn('retry_scaled', stages)
                self.assertIn('retry_median', stages)
                self.assertEqual(score(result, expected, image.size)['status'], 'correct')
                self.assertEqual(assess_unified(image), result)
                if index == 26:
                    verify_exports(path, image, result.grid.boxes)

    def test_fast_path_and_broken_line_never_retry(self):
        image = scenes(((0, 0, 170, 360), (170, 0, 360, 152), (170, 152, 360, 360)))
        with patch('guides._retry_held', side_effect=AssertionError):
            self.assertIs(assess_unified(image).confidence, Confidence.HIGH)
            self.assertIs(assess_unified(broken_sheet(10)).confidence, Confidence.HOLD)
            self.assertIs(assess_unified(broken_sheet(4)).confidence, Confidence.REVIEW)

    def test_continuous_window_rejected_before_filtering(self):
        path, _ = self.example(38, view=True)
        with load_image(path) as image, patch.object(Image.Image, 'filter', side_effect=AssertionError):
            trace = []
            self.assertIs(assess_unified(image, trace=trace).confidence, Confidence.HOLD)
            self.assertIn('retry_edges', dict(trace))

    def test_no_vote_stays_held_and_conflict_needs_review(self):
        path, _ = self.example(7)
        with load_image(path) as image:
            trace = []
            original = assess_unified(image, trace=trace)
            rejected = dict(trace)['scene'].grid.boxes
            with patch('guides._scene_layout', return_value=None):
                self.assertIsNone(_retry_held(image, rejected, None))
            reduced = (round(image.width*.75), round(image.height*.75))
            other = Collage(reduced, ((0, 0, 80, 80), (90, 0, 170, 80), (0, 90, 170, 180)))
            conflict = Assessment(Confidence.HIGH, '', other)
            with patch('guides._scene_layout', side_effect=[conflict, original]):
                result = _retry_held(image, rejected, None)
            self.assertIs(result.confidence, Confidence.REVIEW)
            self.assertEqual(result.grid, original.grid)
            self.assertEqual(result.alternative.source_size, image.size)
            self.assertNotEqual(result.grid, result.alternative)

    def test_missing_axis_stays_held(self):
        path, _ = self.example(6)
        with load_image(path) as image:
            self.assertIs(assess_unified(image).confidence, Confidence.HOLD)
