import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from PIL import Image
from batch import Settings, convert


class BatchTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.settings = Settings(3, 3, 2, 1, 120, 0, 0, False, False, False, True, 'white')
        self.stop = Event()
        self.events = []

    def sheet(self, name, side):
        path = self.folder / name
        image = Image.new('RGB', (3 * side + 6,) * 2, 'white')
        for i in range(9):
            x = 2 + i % 3 * (side + 1)
            y = 2 + i // 3 * (side + 1)
            image.paste((20*i, 50, 40), (x, y, x+side, y+side))
        image.save(path)
        return path

    def notify(self, *event):
        self.events.append(event)

    def test_shared_settings_and_collisions(self):
        existing = self.folder / '사진_animated.gif'
        existing.write_bytes(b'original')
        paths = [self.sheet('사진.png', 8), self.sheet('사진.bmp', 15)]
        convert(paths, self.folder, self.settings, self.notify, self.stop)
        self.assertEqual(existing.read_bytes(), b'original')
        for n, side in enumerate((8, 15), 2):
            with Image.open(self.folder / f'사진_animated_{n}.gif') as gif:
                self.assertEqual(gif.size, (side, side))
                self.assertEqual(gif.n_frames, 9)
                for i in range(9):
                    gif.seek(i)
                    self.assertEqual(gif.info['duration'], 120)
                    self.assertEqual(gif.convert('RGB').getcolors(), [(side**2, (20*i, 50, 40))])

    def test_continue_after_errors(self):
        broken = self.folder / 'broken.png'
        broken.write_bytes(b'invalid')
        tiny = self.folder / 'small.png'
        Image.new('RGB', (3, 3)).save(tiny)
        convert([broken, tiny, self.sheet('ok.png', 8)], self.folder,
                self.settings, self.notify, self.stop)
        self.assertEqual([e[1] for e in self.events if len(e)==3], ['실패','실패','완료'])
        self.assertTrue((self.folder / 'ok_animated.gif').exists())

    def test_stop_after_current(self):
        def cancel(index, state, *args):
            if state.startswith('프레임'):
                self.stop.set()
        convert([self.sheet('a.png', 8), self.sheet('b.png', 8)], self.folder,
                self.settings, cancel, self.stop)
        self.assertTrue((self.folder / 'a_animated.gif').exists())
        self.assertFalse((self.folder / 'b_animated.gif').exists())

    def test_cleanup(self):
        with patch('batch.write_gif', side_effect=OSError('full')):
            convert([self.sheet('a.png', 8)], self.folder, self.settings, self.notify, self.stop)
        self.assertEqual(self.events[-1], (0, '실패', 'full'))
        self.assertFalse(list(self.folder.glob('*.gif')))

    def test_concurrent_exports(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from gif_grid import publish_new

        path = self.sheet('같은 이름.png', 8)
        ready = Barrier(2)

        def race(temp, target):
            if target.name == '같은 이름_animated.gif':
                ready.wait(timeout=10)
            publish_new(temp, target)

        with patch('batch.publish_new', race), ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(convert, [path], self.folder, self.settings,
                                self.notify, self.stop) for _ in range(2)]
            for job in jobs:
                job.result()
        for suffix in ('', '_2'):
            with Image.open(self.folder / f'같은 이름_animated{suffix}.gif') as gif:
                self.assertEqual(gif.n_frames, 9)
                gif.seek(8)
                gif.load()
        self.assertFalse(list(self.folder.glob('*.tmp')))

    def test_publish_denied(self):
        path = self.sheet('deny.png', 8)
        with patch('batch.publish_new', side_effect=PermissionError('denied')):
            convert([path], self.folder, self.settings, self.notify, self.stop)
        self.assertEqual(self.events[-1], (0, '실패', 'denied'))
        self.assertEqual(list(self.folder.iterdir()), [path])

    def test_abrupt_exit_during_write(self):
        import subprocess
        import sys

        source = self.sheet('중단 테스트.png', 8)
        existing = self.folder / '중단 테스트_animated.gif'
        existing.write_bytes(b'keep')
        original = source.read_bytes()
        script = """
import os, sys
from pathlib import Path
from threading import Event
from batch import Settings, convert
def stop_during_write(index, state, *args):
    if state == '프레임 4/9':
        os._exit(23)
source = Path(sys.argv[1])
convert([source], source.parent, Settings(3, 3, 2, 1, 120, 0, 0, False, False,
        False, True, 'white'), stop_during_write, Event())
"""
        result = subprocess.run([sys.executable, '-c', script, str(source)],
                                cwd=Path(__file__).parent, timeout=20)
        self.assertEqual(result.returncode, 23)
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(existing.read_bytes(), b'keep')
        self.assertEqual(list(self.folder.glob('*.gif')), [existing])
        self.assertEqual(len(list(self.folder.glob('.gridgif-*.tmp'))), 1)

    def test_preview_and_export_limits(self):
        from gif_grid import save_gif
        from unittest.mock import Mock

        image = Mock(size=(15006, 15006))
        with self.assertRaises(ValueError) as preview:
            self.settings.plan(image)
        from gif_grid import grid_layout
        layout = grid_layout(*image.size, 3, 3, 2, 1)
        with self.assertRaises(ValueError) as export:
            save_gif(image, layout, list(range(9)), self.folder / 'large.gif')
        self.assertEqual(str(preview.exception), str(export.exception))
        image.crop.assert_not_called()
