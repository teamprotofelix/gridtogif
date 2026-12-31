import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from batch import pixel_digest
from gif_grid import Collage, MeasuredGrid
from review_files import load_reviews, match_reviews, save_reviews
from worklist import GridOverride, Item


class ReviewFileTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.path = self.folder / '검토.gridreview.json'
        image = Image.new('RGBA', (80, 80), 'blue')
        self.item = Item(self.folder / '사진.png', override=GridOverride(2, 3, 2, 3),
                         review_digest=pixel_digest(image))
        image.save(self.item.path)
        self.sources = [(self.item.id, self.item.path)]

    def test_geometry_round_trip_without_paths(self):
        grid = MeasuredGrid((80, 80), ((1, 31), (38, 68)), ((2, 32), (36, 66)))
        collage = Collage((80, 80), ((2, 3, 38, 77), (40, 3, 76, 32), (40, 35, 76, 77)))
        touching = MeasuredGrid((80, 80), ((0, 40), (40, 80)), ((0, 39), (40, 80)))
        for override in (self.item.override, GridOverride(0, 0, 2, 2, touching), GridOverride(0, 0, 2, 2, grid),
                         GridOverride(0, 0, measured=collage)):
            self.item.override = override
            save_reviews(self.path, [self.item])
            self.assertNotIn(str(self.folder), self.path.read_text(encoding='utf-8'))
            matches, failed = match_reviews(self.path, self.sources)
            self.assertEqual(failed, 0)
            self.assertEqual(matches[self.item.id], (override, self.item.review_digest))

    def test_missing_and_changed_sources_are_not_applied(self):
        save_reviews(self.path, [self.item])
        Image.new('RGB', (80, 80), 'green').save(self.item.path)
        self.assertEqual(match_reviews(self.path, self.sources), ({}, 0))
        self.item.path.write_bytes(b'broken')
        self.assertEqual(match_reviews(self.path, self.sources), ({}, 1))
        with patch('review_files.load_image') as read:
            self.assertEqual(match_reviews(self.path, [('x', self.folder / 'other.png')]), ({}, 0))
            read.assert_not_called()

    def test_invalid_later_entry_rejects_document_before_matching(self):
        save_reviews(self.path, [self.item])
        doc = json.loads(self.path.read_text(encoding='utf-8'))
        record = doc['reviews'][0]
        for invalid in (dict(record, name='../path.png'), dict(record, digest='x'),
                        dict(record, name='other', grid=dict(record['grid'], rows=True)), record):
            doc['reviews'] = [record, invalid]
            self.path.write_text(json.dumps(doc), encoding='utf-8')
            with patch('review_files.load_image') as read, self.assertRaises(ValueError):
                match_reviews(self.path, self.sources)
            read.assert_not_called()

    def test_overlap_and_out_of_bounds_are_rejected(self):
        self.item.override = GridOverride(0, 0, measured=Collage((80, 80), ((0, 0, 30, 40),)))
        save_reviews(self.path, [self.item])
        doc = json.loads(self.path.read_text(encoding='utf-8'))
        for invalid in ([20, 0, 35, 50], [30, 0, 81, 10], [30, 0, 30, 50]):
            doc['reviews'][0]['grid']['measured']['boxes'] = [[0, 0, 30, 40], invalid]
            self.path.write_text(json.dumps(doc), encoding='utf-8')
            with self.assertRaises(ValueError):
                load_reviews(self.path)

    def test_conflict_and_write_failure_leave_previous_file(self):
        self.path.write_bytes(b'original')
        duplicate = Item(self.folder / 'copy' / self.item.path.name,
                         override=GridOverride(0, 0, 3, 3), review_digest=self.item.review_digest)
        with self.assertRaises(ValueError):
            save_reviews(self.path, [self.item, duplicate])
        with patch('review_files.os.replace', side_effect=OSError()), self.assertRaises(OSError):
            save_reviews(self.path, [self.item])
        self.assertEqual(self.path.read_bytes(), b'original')
        self.assertFalse(list(self.folder.glob('*.tmp')))
