import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from batch import pixel_digest
from evaluate_unified import cases_for, compare, evaluate, score, summary
from generate_pairs import generate
from gif_grid import Collage
from guides import Assessment, Confidence, assess_unified
from review_files import save_reviews
from worklist import GridOverride, Item


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_development_and_reserved_pairs(self):
        folder = self.folder / 'pairs'
        generate(folder, 'test-reserve')
        cases = json.loads((folder / 'cases.json').read_text(encoding='utf-8'))
        self.assertEqual(len(cases_for(cases, 'dev')), 180)
        self.assertEqual(len(cases_for(cases, 'validation')), 60)
        self.assertEqual(len({row['group'] for row in cases}), 120)
        self.assertEqual(cases[1]['boxes'][0], [0, 0, 208, 242])
        with self.assertRaises(ValueError):
            cases_for([cases[0], dict(cases[1], split='validation')], 'dev')
        with self.assertRaises(ValueError):
            cases_for([cases[0], cases[0]], 'dev')

    def test_order_count_and_direction(self):
        boxes = ((3, 2, 45, 92), (50, 2, 100, 92))
        result = Assessment(Confidence.HIGH, '', Collage((100, 100), boxes))
        row = score(result, [(0, 4, 40, 99), boxes[1]], (100, 100))
        self.assertEqual(row['edges_px'][0], [-3, 2, 5, -7])
        self.assertEqual((row['lost_px'], row['excess_px']), (7, 5))
        self.assertTrue(row['ordered'])
        flipped = score(result, boxes[::-1], (100, 100))
        self.assertFalse(flipped['ordered'])
        self.assertEqual(flipped['status'], 'wrong')
        self.assertEqual(flipped['lost_px'], 0)
        for expected in [[], boxes[:1], [boxes[0], boxes[0]]]:
            mismatch = score(result, expected, (100, 100))
            self.assertIsNone(mismatch['ordered'])
            self.assertIsNone(mismatch['excess_px'])
            self.assertEqual(mismatch['actual_count'], 2)

    def test_trace_does_not_change_decision(self):
        image = Image.new('RGBA', (120, 120), 'white')
        trace = []
        result = assess_unified(image, trace=trace)
        self.assertEqual(result, assess_unified(image))
        self.assertEqual([key for key, _ in trace],
                         ['grid', 'collage', 'scene', 'candidate', 'final'])
        self.assertEqual(trace[-1][1], result)
        self.assertNotEqual(trace[2][1].reason, result.reason)

    def test_source_weighting(self):
        rows = [dict(source='A', status='correct')]*3 + [dict(source='B', status='wrong')]
        self.assertEqual(summary(rows)['source_rates']['correct'], .5)
        self.assertEqual(summary([])['source_rates'], {})

    def test_comparison(self):
        row = dict(file='a', expected=[], status='wrong', boxes=((0, 0, 50, 50),), digest='1')
        old = dict(file='a', expected=[], status='hold', boxes=[])
        report = compare([row], dict(cases=[old]))
        self.assertEqual(report['transitions'], {'hold->wrong': 1})
        self.assertEqual(report['changed'], ['a'])
        self.assertTrue(report['legacy'])
        for before in [[], [old, old], [dict(old, expected=[[1, 2, 3, 4]])], [dict(old, digest='2')]]:
            with self.assertRaises(ValueError):
                compare([row], dict(cases=before))

    def test_explicit_local_review_only(self):
        image = Image.new('RGBA', (80, 80), 'green')
        path = self.folder / '사진.png'
        image.save(path)
        manifest = self.folder / 'cases.json'
        manifest.write_text(json.dumps([dict(source='photo', file=path.name,
                                             split='dev', reviewed=True)]), encoding='utf-8')
        reviews = self.folder / 'test.gridreview.json'
        item = Item(path, review_digest=pixel_digest(image), override=GridOverride(0, 0, 2, 2))
        save_reviews(reviews, [item])
        with self.assertRaises(ValueError):
            evaluate(manifest, 'dev')
        with self.assertRaises(ValueError):
            evaluate(manifest, 'validation', confirmed_reviews=reviews)
        result = evaluate(manifest, 'dev', confirmed_reviews=reviews)
        self.assertEqual(result['cases'][0]['expected'][0], [0, 0, 40, 40])
        boxes = ((0, 0, 39, 80), (41, 0, 80, 80))
        item.override = GridOverride(0, 0, measured=Collage(image.size, boxes))
        save_reviews(reviews, [item])
        result = evaluate(manifest, 'dev', confirmed_reviews=reviews)
        self.assertEqual(result['cases'][0]['expected'], [list(b) for b in boxes])
        Image.new('RGBA', image.size, 'red').save(path)
        with self.assertRaises(ValueError):
            evaluate(manifest, 'dev', confirmed_reviews=reviews)
