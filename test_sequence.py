from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from sequence import Sequence


class SequenceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.red = self.folder / 'red.png'
        self.blue = self.folder / 'blue.png'
        self.dest = self.folder / 'result.gif'
        Image.new('RGB', (100, 50), 'red').save(self.red)
        Image.new('RGB', (20, 60), 'blue').save(self.blue)

    def test_order_duration_fit_and_background(self):
        seq = Sequence((self.red, self.blue), 350, 80, 'black', False)
        seq.save(self.dest)
        with Image.open(self.dest) as gif:
            self.assertEqual((gif.size, gif.n_frames), ((80, 40), 2))
            self.assertNotIn('loop', gif.info)
            self.assertEqual(gif.convert('RGB').getpixel((1, 1)), (255, 0, 0))
            gif.seek(1)
            self.assertEqual(gif.info['duration'], 350)
            rgb = gif.convert('RGB')
            self.assertEqual(rgb.getpixel((40, 1)), (0, 0, 255))
            self.assertEqual(rgb.getpixel((1, 1)), (0, 0, 0))

    def test_invalid_inputs_and_atomic_save(self):
        self.dest.write_bytes(b'keep')
        with self.assertRaises(ValueError):
            Sequence((self.red,)).save(self.dest, overwrite=True)
        with self.assertRaises(ValueError):
            Sequence((self.red, self.blue), duration=123)
        with self.assertRaises(FileExistsError):
            Sequence((self.red, self.blue)).save(self.dest)
        self.blue.write_bytes(b'broken')
        with self.assertRaises(OSError):
            Sequence((self.red, self.blue)).save(self.dest, overwrite=True)
        self.assertEqual(self.dest.read_bytes(), b'keep')
        self.assertFalse(list(self.folder.glob('*.tmp')))

    def test_alpha_and_merged_delays(self):
        Image.new('RGBA', (20, 60), (0, 0, 255, 0)).save(self.blue)
        Sequence((self.blue, self.red, self.red), max_side=0).save(self.dest)
        with Image.open(self.dest) as gif:
            self.assertEqual(gif.size, (20, 60))
            self.assertEqual(gif.info['loop'], 0)
            self.assertEqual(gif.convert('RGB').getpixel((10, 30)), (255, 255, 255))
            gif.seek(1)
            self.assertEqual(gif.info['duration'], 400)
