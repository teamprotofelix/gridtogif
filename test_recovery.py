from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from PIL import Image

from batch import Settings, run_jobs, snapshot, targets, apply_update
from worklist import WorkList


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.settings = Settings(3, 3, 0, 0, 200, 0, 0, False, False, False, True, 'white')
        self.work = WorkList()
        self.stop = Event()

    def create(self, count):
        paths = [self.folder / f'원본 {i}.png' for i in range(count)]
        for i, path in enumerate(paths):
            Image.new('RGB', (30, 30), (i, 30, 40)).save(path)
        self.work.add(paths)
        return list(self.work.items.values())

    def run_plan(self, jobs, hook=None):
        def notify(update):
            apply_update(self.work.items[update.job.id], update)
            if hook:
                hook(update)
        self.stop.clear()
        return run_jobs(jobs, notify, self.stop)

    def test_retry_two_of_one_hundred(self):
        items = self.create(100)
        for item in items[-2:]:
            item.path.write_bytes(b'corrupt')
        initial = snapshot(items, self.settings, self.folder)
        self.run_plan(initial)
        saved = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.folder.glob('*.gif')}
        self.assertEqual(len(saved), 98)
        self.assertEqual(targets(items, 'retry'), items[-2:])
        self.assertEqual(targets(items, 'new'), [])
        for item in items[-2:]:
            self.assertIn('읽기 실패', item.error)
            Image.new('RGB', (30, 30), 'red').save(item.path)
        retry = snapshot(targets(items, 'retry'), replace(self.settings, duration=400))
        self.run_plan(retry)
        self.assertTrue(all(item.state == '완료' for item in items))
        self.assertEqual(len(list(self.folder.glob('*.gif'))), 100)
        for path, original in saved.items():
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), original)
        with Image.open(items[-1].result) as gif:
            self.assertEqual(gif.info['duration'], 3600)

    def test_stop_and_resume_only_unstarted(self):
        items = self.create(4)
        items[-1].checked = False
        jobs = snapshot(targets(items, 'new'), self.settings, self.folder)
        items[0].checked = False
        def stop_first(update):
            if update.frame:
                self.stop.set()
        self.run_plan(jobs, stop_first)
        self.assertEqual([i.state for i in items], ['완료', '미처리', '미처리', '대기'])
        remaining = snapshot(targets(items, 'resume'))
        self.assertEqual(remaining, jobs[1:])
        self.run_plan(remaining)
        self.assertEqual(len(list(self.folder.glob('*.gif'))), 3)
        self.assertEqual(targets(items, 'resume'), [])

    def test_stop_at_end_and_explicit_reexport(self):
        items = self.create(2)
        jobs = snapshot(items, self.settings, self.folder)
        self.run_plan(jobs, lambda e: self.stop.set() if e.job == jobs[-1] and e.state == '완료' else None)
        self.assertEqual(targets(items, 'resume'), [])
        self.assertFalse(targets(items, 'new'))
        self.run_plan(snapshot(targets(items, 'all'), self.settings, self.folder))
        self.assertEqual(len(list(self.folder.glob('*.gif'))), 4)

    def test_directory_deleted_and_recovered(self):
        items = self.create(2)
        out = self.folder / 'out'
        out.mkdir()
        jobs = snapshot(items, self.settings, out)
        out.rmdir()
        self.run_plan(jobs)
        for item in items:
            self.assertIn('쓰기 실패', item.error)
        self.run_plan(snapshot(targets(items, 'retry'), folder=self.folder))
        self.assertTrue(all(i.result.is_file() for i in items))

    def test_grid_and_memory(self):
        items = self.create(1)
        self.run_plan(snapshot(items, replace(self.settings, outer=99), self.folder))
        self.assertIn('격자 불일치', items[0].error)
        with patch('batch.load_image', side_effect=MemoryError):
            self.run_plan(snapshot(items, self.settings, self.folder))
        self.assertIn('메모리 제한', items[0].error)

    def test_auto_resume_and_retry_use_fresh_detection(self):
        from batch import recovery_jobs
        from test_confidence import broken_sheet
        items = self.create(3)
        for item in items:
            broken_sheet(0).save(item.path)
        jobs = snapshot(items, self.settings, self.folder, automatic=True)
        self.run_plan(jobs, lambda u: self.stop.set() if u.frame else None)
        self.assertEqual([i.state for i in items], ['완료', '미처리', '미처리'])
        broken_sheet(10).save(items[1].path)
        items[2].path.write_bytes(b'corrupt')
        remaining = recovery_jobs(targets(items, 'resume'))
        self.assertEqual(remaining, jobs[1:])
        self.run_plan(remaining)
        self.assertEqual([i.state for i in items], ['완료', '보류', '실패'])
        broken_sheet(4).save(items[2].path)
        self.run_plan(recovery_jobs(targets(items, 'retry')))
        self.assertEqual(items[2].state, '확인 필요')
        self.assertFalse(targets(items, 'new'))
        self.assertEqual(len(list(self.folder.glob('*.gif'))), 1)

    def test_reviewed_targets_and_recovery_detect_same_size_replacement(self):
        from batch import pixel_digest, recovery_jobs
        from gif_grid import load_image
        items = self.create(5)
        first, unchecked, done, pending, new = items
        for item in items[:-1]:
            with load_image(item.path) as source:
                item.review_digest = pixel_digest(source)
        unchecked.checked = False
        done.state = '완료'
        pending.state = '확인 필요'
        self.assertEqual(targets(items, 'reviewed'), [first])
        self.assertEqual(targets(items, 'new'), [first, new])
        job, = snapshot([first], self.settings, self.folder)
        first.job = job
        first.state = '미처리'
        Image.new('RGB', (30, 30), 'green').save(first.path)
        first.result = self.folder / 'previous.gif'
        first.result.write_bytes(b'keep')
        self.run_plan(recovery_jobs(targets(items, 'resume')))
        self.assertEqual(first.state, '확인 필요')
        self.assertIn('원본이 변경', first.auto_note)
        self.assertEqual(first.result.read_bytes(), b'keep')
        self.assertFalse(list(self.folder.glob('*animated*')))
        self.assertFalse(targets(items, 'reviewed'))
        self.assertIsNone(snapshot([first], self.settings, self.folder,
                                   automatic=True)[0].review_digest)

    def test_review_digest_covers_dimensions_and_alpha(self):
        from batch import pixel_digest
        image = Image.new('RGBA', (16, 32), 'red')
        original = pixel_digest(image)
        self.assertEqual(original, pixel_digest(image.copy()))
        self.assertNotEqual(original, pixel_digest(Image.new('RGBA', (32, 16), 'red')))
        image.putpixel((15, 31), (255, 0, 0, 0))
        self.assertNotEqual(original, pixel_digest(image))
