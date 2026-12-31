"""Local and multiscale evidence for ambiguous photo boundaries."""
import unittest
from unittest.mock import patch

from PIL import Image

from gif_grid import Collage
from guides import (Assessment, Confidence, _frame_spans, _middle_split,
                    _reduced_boxes, assess_unified)
from test_unified import scenes


class RefinementTests(unittest.TestCase):
    def test_independent_colored_margins(self):
        for color in ('white', '#86a9cd', '#202020'):
            image = Image.new('RGBA', (300, 300), color)
            xs, ys = ((0, 148), (152, 300)), ((0, 145), (155, 300))
            expected = ((0, 148), (152, 293)), ((3, 145), (155, 295))
            for a, c in expected[0]:
                for b, d in expected[1]:
                    image.paste('#b05629', (a, b, c, d))
            self.assertEqual(_frame_spans(image, xs, ys), expected)

    def test_similar_content_does_not_extend_margin_across_many_rows(self):
        image = Image.new('RGBA', (300, 300), 'white')
        spans = ((0, 148), (152, 300))
        for x, r in spans:
            for y, b in ((0, 148), (152, 295)):
                image.paste('blue' if x else '#fafafa', (x, y, r, b))
        _, ys = _frame_spans(image, spans, spans)
        self.assertLessEqual(abs(ys[-1][1]-295), 1)

    def test_missing_center_needs_both_sources_of_evidence(self):
        image = Image.new('RGBA', (360, 240), 'red')
        columns = [[(0, 0, 120, 120), (0, 120, 120, 240)], [(120, 0, 240, 240)],
                   [(240, 0, 360, 120), (240, 120, 360, 240)]]
        boxes = tuple((x, y, x+120, y+120) for y in (0, 120) for x in (0, 120, 240))
        with patch('guides._reduced_boxes', return_value=boxes):
            self.assertIsNone(_middle_split(image, columns))
            image.paste('blue', (120, 120, 240, 240))
            self.assertEqual(_middle_split(image, columns), boxes)
        with patch('guides._reduced_boxes', return_value=()):
            self.assertIsNone(_middle_split(image, columns))

    def test_tee_conflict_keeps_both_if_reduced_evidence_missing(self):
        boxes = ((0, 0, 170, 360), (170, 0, 360, 152), (170, 152, 360, 360))
        image = scenes(boxes).convert('RGBA')
        pair = Collage(image.size, (boxes[0], (170, 0, 360, 360)))
        self.assertEqual(len(_reduced_boxes(image)), 3)
        with patch('guides.assess_auto_collage', return_value=Assessment(Confidence.REVIEW, '', pair)):
            accepted = assess_unified(image)
            self.assertEqual(accepted.confidence, Confidence.HIGH)
            self.assertEqual(accepted.grid.boxes, boxes)
            with patch('guides._reduced_boxes', return_value=()):
                review = assess_unified(image)
                self.assertEqual(review.confidence, Confidence.REVIEW)
                self.assertEqual(review.grid, pair)
                self.assertEqual(review.alternative.boxes, boxes)
