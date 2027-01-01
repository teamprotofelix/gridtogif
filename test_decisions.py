from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from batch import Job, Settings, Update, process
from decisions import DecisionCache
from export_events import ExportEvents
from gif_grid import InputChanged, save_gif, source_identity
from guides import Assessment, Confidence
from preview import PreviewCache, Request
from test_measured import sheet
from thumbnails import Thumbnail


class DecisionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = self.folder / '격자.png'
        self.image, self.boxes = sheet((2, 4), (3,), (1, 2, 3, 4))
        self.image.save(self.path)
        self.settings = Settings(2, 3, 0, 0, 200, 0, 0, False, False, False, True, 'white')
        self.req = Request(self.path, self.settings, (320, 280), (120, 100), True)
        self.job = Job('1', self.path, self.settings, self.folder, True, None)
        self.cache = PreviewCache()

    def export(self, job):
        return process(job, lambda _: None, decisions=self.cache.decisions)

    def test_preview_reuses_geometry_only_and_rechecks_limit(self):
        preview = self.cache.compute(self.req)
        with patch('batch.analyze', side_effect=AssertionError), patch('preview.analyze', side_effect=AssertionError):
            again = PreviewCache(self.cache.decisions).compute(self.req)
            self.assertEqual(again.digest, preview.digest)
            settings = replace(self.settings, reverse=True, output='photos', limit=2)
            result = self.export(replace(self.job, settings=settings, review_digest=preview.digest))
            self.assertEqual(result.state, '완료')
            self.assertEqual(len(result.photo_paths), 2)
            for path, box in zip(result.photo_paths, reversed(self.boxes)):
                with Image.open(path) as output:
                    self.assertEqual(output.tobytes(), self.image.crop(box).tobytes())
            limited = self.export(replace(self.job, settings=replace(settings, limit=7)))
            self.assertEqual(limited.state, '확인 필요')
            self.assertEqual(self.export(self.job).state, '완료')

    def test_mode_and_pixels_guard_even_if_file_metadata_matches(self):
        preview = self.cache.compute(self.req)
        changed = self.image.copy()
        changed.putpixel((9, 9), (34, 50, 230, 0))
        with patch('batch.analyze', return_value=Assessment(Confidence.HOLD, '검사')) as analyze:
            self.assertEqual(self.export(replace(self.job, collage=False)).state, '보류')
            with patch('batch.load_image', side_effect=lambda path: changed.copy()):
                self.assertEqual(self.export(self.job).state, '보류')
                approved = replace(self.job, review_digest=preview.digest)
                self.assertEqual(self.export(approved).state, '확인 필요')
            self.assertEqual(analyze.call_count, 2)
        self.assertFalse(list(self.folder.glob('*.gif')))

    def test_lru_and_low_confidence_isolation(self):
        cache = DecisionCache(2)
        for n in range(3):
            path = self.folder / f'{n}.png'
            self.image.save(path)
            PreviewCache(cache).compute(replace(self.req, path=path))
            if n == 1:
                first = source_identity(self.folder / '0.png')
                self.assertIsNotNone(cache.lookup(first, None, self.image))
        self.assertIsNotNone(cache.lookup(first, None, self.image))
        self.assertIsNone(cache.lookup(source_identity(self.folder / '1.png'), None, self.image))
        self.assertIsNotNone(cache.lookup(source_identity(path), None, self.image))
        cache.remember(first, False, b'x', Assessment(Confidence.REVIEW, '검토'))
        self.assertIsNone(cache.lookup(first, False, self.image, b'x'))

    def test_change_during_encoding_does_not_publish(self):
        for output in ('photos', 'gif'):
            self.image.save(self.path)
            settings = replace(self.settings, output=output)

            def change(update):
                if update.frame == 1:
                    self.path.unlink()

            result = process(replace(self.job, settings=settings), change)
            self.assertEqual(result.state, '확인 필요')
            self.assertEqual(list(self.folder.iterdir()), [])

    def test_manual_gif_and_thumbnail_keep_existing_files(self):
        dest = self.folder / 'keep.gif'
        dest.write_bytes(b'keep')
        layout, order = self.settings.plan(self.image)
        with self.assertRaises(InputChanged):
            save_gif(self.image, layout, order, dest, expected=source_identity(self.path),
                     progress=lambda n, total: self.path.unlink(missing_ok=True))
        self.assertEqual(dest.read_bytes(), b'keep')
        self.image.save(self.path)
        original = Thumbnail.render

        def change(settings, source):
            result = original(settings, source)
            source.unlink()
            return result

        with patch.object(Thumbnail, 'render', change), self.assertRaises(InputChanged):
            Thumbnail().save(self.path, self.folder)
        self.assertEqual(list(self.folder.iterdir()), [dest])

    def test_progress_is_coalesced_without_dropping_results(self):
        events = ExportEvents()
        updates = [Update(self.job, '처리 중', i, 144) for i in range(145)]
        for update in updates:
            events.put(update)
        finished = Update(self.job, '완료')
        events.put(finished)
        events.put(('finished', None))
        self.assertEqual(list(events.drain(limit=2, seconds=10)), [updates[0], updates[-1]])
        self.assertEqual(list(events.drain(seconds=10)), [finished, ('finished', None)])

    def test_same_stem_hints_and_late_collision(self):
        from threading import Event
        from batch import run_jobs
        from gif_grid import publish_new
        jobs = []
        for i in range(10):
            path = self.folder / str(i) / 'sheet.png'
            path.parent.mkdir()
            self.image.save(path)
            jobs.append(replace(self.job, id=str(i), path=path, automatic=False))
        existing = self.folder / 'sheet_animated_4.gif'
        existing.write_bytes(b'keep')
        results = []
        with patch('batch.publish_new', wraps=publish_new) as publish:
            run_jobs(jobs, results.append, Event())
            self.assertEqual(publish.call_count, 11)
        self.assertEqual(existing.read_bytes(), b'keep')
        self.assertEqual(len({r.result for r in results if r.state == '완료'}), 10)
        reserved = self.folder / 'sheet_4_006.png'
        reserved.write_bytes(b'keep')
        photos = [replace(j, settings=replace(j.settings, output='photos')) for j in jobs]
        results.clear()
        run_jobs(photos, results.append, Event())
        self.assertEqual(reserved.read_bytes(), b'keep')
        sets = [r.photo_paths for r in results if r.state == '완료']
        self.assertEqual(len({p for paths in sets for p in paths}), 60)
        self.assertEqual(sets[3][0].name, 'sheet_5_001.png')

    def test_repeated_sequence_paths_preserve_order_and_orientation(self):
        from threading import Event
        from sequence import Sequence, source_stamp
        from sequence_panel import PreviewCache as SequenceCache
        source = self.folder / '회전.jpg'
        exif = Image.Exif()
        exif[274] = 6
        Image.new('RGB', (64, 32), 'red').save(source, exif=exif)
        Image.new('RGBA', (32, 64), (0, 0, 255, 0)).save(self.path)
        sequence = Sequence((source, self.path, source))
        with patch('sequence_panel.source_stamp', wraps=source_stamp) as stamp:
            size, frames, stamps = SequenceCache().prepare(sequence, Event())
            self.assertEqual(stamp.call_count, 2)
        self.assertIs(frames[0], frames[2])
        self.assertEqual(size, (32, 64))
        path = sequence.save(self.folder / 'sequence.gif', expected=stamps)
        with Image.open(path) as gif:
            self.assertEqual(gif.n_frames, 3)
            for i, green in enumerate((0, 255, 0)):
                gif.seek(i)
                self.assertEqual(gif.convert('RGB').getpixel((10, 10))[1], green)
