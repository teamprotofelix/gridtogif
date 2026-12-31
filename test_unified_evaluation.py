"""Regression cases for the default detector and local benchmark."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image, ImageDraw

from evaluate_unified import cases_for, score, verify_exports
from guides import Confidence, _flat_band, _frame_spans, assess_unified
from test_unified import scenes


class UnifiedEvaluationTests(unittest.TestCase):
    def test_separate_originals_and_variants(self):
        first = dict(file='a.png', source='A', split='dev')
        other = dict(file='b.jpg', source='B', split='validation')
        self.assertEqual(cases_for([first, other], 'dev'), [first])
        for variant in (dict(other, source='A'), dict(other, file='a.png')):
            with self.assertRaises(ValueError):
                cases_for([first, variant], 'dev')

    def test_coloured_asymmetric_and_ordered_round_trip(self):
        boxes = ((0, 0, 210, 360), (216, 0, 360, 135), (216, 141, 360, 360))
        image = scenes(boxes)
        pen = ImageDraw.Draw(image)
        pen.rectangle((210, 0, 215, 359), '#674e85')
        pen.rectangle((216, 135, 359, 140), '#674e85')
        result = assess_unified(image)
        self.assertIs(result.confidence, Confidence.HIGH)
        self.assertEqual(result.grid.boxes, boxes)
        self.assertEqual(score(result, boxes[::-1], image.size)['status'], 'wrong')
        self.assertEqual(score(result, [], image.size)['status'], 'wrong')
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'sheet.png'
            image.save(path)
            verify_exports(path, image.convert('RGBA'), boxes)

    def test_verify_equal_frames_with_combined_duration(self):
        from test_measured import sheet
        image, boxes = sheet((3,), (4,), (2, 2, 2, 2))
        image.paste(image.crop(boxes[0]), boxes[1])
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'repeat.png'
            image.save(path)
            verify_exports(path, image, boxes)

    def test_dark_frame_keeps_manual_candidate(self):
        image = Image.new('RGB', (360, 360))
        pen = ImageDraw.Draw(image)
        for y in range(360):
            pen.line((0, y, 359, y), fill=(60+y//3, 80+y//3, 123))
        pen.rectangle((177, 0, 182, 359), '#191919')
        pen.rectangle((0, 177, 359, 182), '#191919')
        result = assess_unified(image)
        self.assertIs(result.confidence, Confidence.REVIEW)
        self.assertIn('창틀', result.reason)
        self.assertEqual(result.grid.dimensions, (2, 2))

    def test_one_sided_band_requires_texture_on_both_sides(self):
        strip = Image.new('RGB', (128, 80), 'white')
        strip.paste('blue', (0, 0, 64, 80))
        strip.paste('#795376', (0, 32, 128, 38))
        # The first JPEG row outside the gutter may have muted contrast.
        strip.paste('#898989', (0, 38, 64, 39))
        strip.paste('#606060', (64, 38, 128, 39))
        for cut in (32, 38):
            self.assertEqual(_flat_band(strip, cut), (32, 38))
        strip.paste('#795376', (0, 38, 128, 80))
        self.assertEqual(_flat_band(strip, 32), (32, 32))

    def test_only_trim_confirmed_frame(self):
        image = Image.new('RGBA', (124, 124), 'white')
        axis = ((0, 60), (64, 124))
        for x in (4, 64):
            for y in (4, 64):
                image.paste('green', (x, y, x+56, y+56))
        self.assertEqual(_frame_spans(image, axis, axis), (((4, 60), (64, 120)),)*2)
        image.paste('green', (0, 0, 124, 4))
        self.assertEqual(_frame_spans(image, axis, axis),
                         (((4, 60), (64, 120)), ((0, 60), (64, 120))))
