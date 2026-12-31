"""Boundary regressions for matched windows, T layouts and nested sheets."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from batch import Job, Settings, process
from evaluate_unified import score
from generate_evaluation import generate_pairs, fixture
from gif_grid import load_image
from guides import Confidence, _nested_panels, assess_unified


class SceneContinuityTests(unittest.TestCase):
    def test_same_geometry_different_scenes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / 'pairs'
            generate_pairs(root)
            cases = json.loads((root / 'cases.json').read_text(encoding='utf-8'))
            # Two orientations of the T, then an asymmetric four-panel layout.
            for index in (1, 5, 9):
                view, photos = cases[2*index:2*index+2]
                for case in (view, photos):
                    with self.subTest(file=case['file']), load_image(root / case['file']) as image:
                        result = assess_unified(image)
                        self.assertEqual(result.grid.boxes, tuple(map(tuple, photos['boxes'])))
                        if case is view:
                            self.assertIs(result.confidence, Confidence.REVIEW)
                            self.assertIn('창틀', result.reason)
                        else:
                            self.assertIs(result.confidence, Confidence.HIGH)

    def test_continuous_view_writes_neither_output(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / 'pairs'
            generate_pairs(root)
            out = Path(tmp) / 'out'
            out.mkdir()
            for mode in ('photos', 'gif'):
                settings = Settings(1, 1, 0, 0, 200, 0, 0, False, False, False, True,
                                    'white', output=mode)
                result = process(Job('view', root/'view-5.png', settings, out, True, None),
                                 lambda _: None)
                self.assertEqual(result.state, '확인 필요')
            self.assertFalse(list(out.iterdir()))

    def test_nested_jpeg_and_transpose(self):
        image, boxes = fixture('nested', 27)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'nested.jpg'
            image.save(path, quality=85)
            with load_image(path) as sheet:
                for transposed in (False, True):
                    sample = sheet.transpose(Image.Transpose.TRANSPOSE) if transposed else sheet
                    expected = sorted(((y, x, b, r) for x, y, r, b in boxes),
                                      key=lambda box: (box[1], box[0])) if transposed else boxes
                    result = assess_unified(sample)
                    self.assertEqual(score(result, expected, sample.size)['status'], 'correct')

    def test_unrelated_stripe_inside_panel_is_not_a_matching_gutter(self):
        image = Image.new('RGBA', (300, 300), 'green')
        image.paste('white', (0, 140, 300, 146))
        image.paste('black', (155, 215, 300, 221))
        boxes = [(0, 0, 300, 140), (0, 146, 149, 300), (155, 146, 300, 300)]
        self.assertEqual(_nested_panels(image, boxes, False, (140, 146)), boxes)
