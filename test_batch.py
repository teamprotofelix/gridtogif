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
        with patch('batch.save_gif', side_effect=OSError('full')):
            convert([self.sheet('a.png', 8)], self.folder, self.settings, self.notify, self.stop)
        self.assertEqual(self.events[-1], (0, '실패', 'full'))
        self.assertFalse(list(self.folder.glob('*.gif')))
