from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from PIL import Image

from batch import Settings
from gif_grid import make_frame
from preview import PreviewCache, PreviewWorker, Request


class PreviewTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'sheet.png'
        image = Image.new('RGB', (120, 60), 'red')
        image.paste('blue', (60, 0, 120, 60))
        image.save(self.path)
        settings = Settings(1, 2, 0, 0, 200, 0, 0, False, False, False, True, 'white')
        self.request = Request(self.path, settings, (160, 90), (80, 80))

    def test_auto_cache_and_limit(self):
        from batch import analyze, Job, process
        from test_measured import sheet
        image, boxes = sheet((2, 4), (3,), (1, 2, 3, 4))
        image.save(self.path)
        cache = PreviewCache()
        with patch('preview.analyze', wraps=analyze) as detect:
            for mode in ('gif', 'photos'):
                settings = replace(self.request.settings, output=mode, column_first=True,
                                   reverse=True, pingpong=True, limit=4)
                req = replace(self.request, automatic=True, settings=settings)
                result = cache.compute(req)
                self.assertEqual(result.layout.boxes, boxes)
                self.assertIsNotNone(result.digest)
                job = Job('id', self.path, settings, self.path.parent, True, None)
                update = process(job, lambda _: None)
                self.assertEqual(update.state, '완료')
                self.assertEqual((result.layout, result.order), update.job.settings.plan(image))
            limited = cache.compute(replace(req, settings=replace(settings, limit=7)))
            self.assertIn('6 이하', limited.warning)
            self.assertIsNone(limited.digest)
            self.assertEqual(detect.call_count, 1)
            cache.compute(replace(req, collage=False))
            self.assertEqual(detect.call_count, 2)

    def test_no_candidate_preserves_manual_example(self):
        from guides import Assessment, Confidence
        with patch('preview.analyze', return_value=Assessment(Confidence.HOLD, '불명확')):
            result = PreviewCache().compute(replace(self.request, automatic=True))
        self.assertIn('수동 예시', result.hint)
        self.assertIn('불명확', result.warning)
        self.assertEqual(result.order, [0, 1])
        self.assertIsNone(result.digest)

    def test_cache_dependencies(self):
        cache = PreviewCache()
        req = self.request
        with patch('preview.make_frame', wraps=make_frame) as make:
            initial = cache.compute(req)
            reverse = cache.compute(replace(req, settings=replace(req.settings, reverse=True)))
            self.assertIs(initial.frames[0], reverse.frames[1])
            self.assertIs(initial.source, reverse.source)
            larger = cache.compute(replace(req, source_box=(300, 300)))
            self.assertIs(initial.frames[1], larger.frames[1])
            changed = cache.compute(replace(req, settings=replace(req.settings, background='black')))
            self.assertIs(initial.original, changed.original)
            self.assertEqual(make.call_count, 4)
            small = cache.compute(replace(req, frame_box=(32, 32)))
            self.assertEqual(small.frames[0].size, (20, 20))
            self.assertEqual(make.call_count, 6)
            grid = cache.compute(replace(req, settings=replace(req.settings, cols=1)))
            self.assertEqual(len(grid.frames), 1)
            self.assertIsNot(initial.source, grid.source)

    def test_late_error_and_intermediate_request_are_discarded(self):
        worker = PreviewWorker()
        self.addCleanup(worker.close)
        entered, release = threading.Event(), threading.Event()
        calls = []

        def slow(cache, request):
            calls.append(request.path)
            if request.path == self.path:
                entered.set()
                release.wait(3)
                raise ValueError('stale')
            return request.path

        with patch.object(PreviewCache, 'compute', slow):
            worker.submit(self.request)
            self.assertTrue(entered.wait(3))
            worker.submit(replace(self.request, path=Path('skip')))
            worker.submit(replace(self.request, path=Path('latest')))
            release.set()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                result = worker.take()
                if result is not None:
                    break
                time.sleep(.01)
            self.assertEqual(calls, [self.path, Path('latest')])
            self.assertEqual(result, (Path('latest'), None))

    def test_close_during_load_drops_completed_result(self):
        worker = PreviewWorker()
        self.addCleanup(worker.close)
        entered, release = threading.Event(), threading.Event()

        def blocked(cache, request):
            entered.set()
            release.wait(3)
            return request.path

        with patch.object(PreviewCache, 'compute', blocked):
            worker.submit(self.request)
            self.assertTrue(entered.wait(3))
            worker.close()
            worker.submit(self.request)
            release.set()
            worker.thread.join(3)
        self.assertFalse(worker.thread.is_alive())
        self.assertIsNone(worker.take())

    def test_file_replacement_invalidates_cache(self):
        cache = PreviewCache()
        first = cache.compute(self.request)
        Image.new('RGB', (100, 80), 'green').save(self.path)
        new = cache.compute(self.request)
        self.assertIsNot(first.original, new.original)
        self.assertEqual(new.original.size, (100, 80))
        self.assertEqual(new.frames[0].getpixel((0, 0)), (0, 128, 0))
