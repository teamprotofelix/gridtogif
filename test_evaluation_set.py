import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from batch import pixel_digest
from evaluate_unified import cases_for
from generate_evaluation import generate


class EvaluationTests(unittest.TestCase):
    def test_distinct_sources_and_balanced_splits(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'benchmark'
            generate(folder)
            cases = json.loads((folder / 'cases.json').read_text(encoding='utf-8'))
            self.assertEqual(len({row['source'] for row in cases}), 100)
            digests = set()
            for split, n in [('dev', 6), ('validation', 4)]:
                rows = cases_for(cases, split)
                self.assertEqual(len(rows), 10*n)
                self.assertEqual(sum(bool(row['boxes']) for row in rows), 6*n)
                for row in rows:
                    with Image.open(folder / row['file']) as image:
                        digests.add(pixel_digest(image.convert('RGBA')))
                        for a, b, c, d in row['boxes']:
                            self.assertTrue(0 <= a < c <= image.width and 0 <= b < d <= image.height)
            self.assertEqual(len(digests), 100)
