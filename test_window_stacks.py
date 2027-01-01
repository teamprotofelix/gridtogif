"""Multiple partial separators and continuity across underestimated window bars."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from evaluate_unified import score
from generate_evaluation import generate_stacks
from generate_pairs import pair
from gif_grid import Collage, load_image
from guides import (Confidence, _continuous_scene, _nested_panels, assess_unified)


class WindowStackTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name) / 'samples'

    def test_same_layout_distinct_scenes_and_windows(self):
        self.folder.mkdir()
        for index in (3, 17):
            for case in pair(self.folder, 'fresh35', index, 'dev', True):
                path = self.folder.parent / case['file']
                with self.subTest(name=path.name), load_image(path) as image:
                    result = assess_unified(image)
                    if case['boxes']:
                        self.assertEqual(score(result, case['boxes'], image.size)['status'], 'correct')
                    else:
                        self.assertIs(result.confidence, Confidence.REVIEW)
                        self.assertIn('창틀', result.reason)
                        self.assertIsNotNone(result.grid)

    def test_zero_and_one_pixel_dividers(self):
        for gap in (0, 1):
            image = Image.new('RGB', (320, 320), 'white')
            draw = ImageDraw.Draw(image)
            for y in range(320):
                draw.line((0, y, 319, y), fill=(y % 128, 255-y % 128, 90))
            draw.rectangle((157, 0, 162, 319), fill='gray')
            draw.rectangle((0, 157, 319, 162), fill='gray')
            spans = [(0, 160), (160+gap, 320)]
            grid = Collage(image.size, tuple((x, y, r, b) for y, b in spans for x, r in spans))
            self.assertTrue(_continuous_scene(image, grid))
            # A repeated, plain background alone must not trigger review.
            image.paste('white', (0, 0, 320, 320))
            for i, (x, y, r, b) in enumerate(grid.boxes):
                draw.ellipse((x+45+i*5, y+50, x+85+i*5, y+90), fill='orange')
            self.assertFalse(_continuous_scene(image, grid))

    def test_nested_rows_and_columns(self):
        generate_stacks(self.folder)
        cases = json.loads((self.folder/'cases.json').read_text(encoding='utf-8'))
        for i in (0, 5, 6, 7):
            case = cases[i]
            with self.subTest(i=i), load_image(self.folder/case['file']) as image:
                result = assess_unified(image)
                self.assertEqual(score(result, case['boxes'], image.size)['status'], 'correct')

    def test_no_extra_panels_without_second_scale(self):
        image = Image.new('RGBA', (400, 400), 'red')
        image.paste('white', (0, 120, 400, 128))
        image.paste('white', (200, 128, 208, 400))
        image.paste('blue', (208, 220, 400, 305))
        image.paste('white', (208, 212, 400, 220))
        image.paste('white', (208, 305, 400, 313))
        boxes = [(0, 0, 400, 120), (0, 128, 200, 400), (208, 128, 400, 400)]
        with patch('guides._seams', side_effect=[(), (), ((212, 220), (305, 313)), ()]):
            self.assertEqual(_nested_panels(image, boxes, False, (120, 128)), boxes)
        # Two shelves over a single background also lack separate panel evidence.
        image.paste('red', (208, 220, 400, 305))
        self.assertEqual(_nested_panels(image, boxes, False, (120, 128)), boxes)
