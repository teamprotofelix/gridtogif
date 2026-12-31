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

    def test_cache_reuse_geometry_and_missing_photo(self):
        from threading import Event
        from unittest.mock import patch
        from sequence_panel import PreviewCache, load_image
        cache, stop = PreviewCache(), Event()
        with patch('sequence_panel.load_image', wraps=load_image) as load:
            seq = Sequence((self.red, self.blue, self.red))
            size, frames, stamps = cache.prepare(seq, stop)
            self.assertEqual(load.call_count, 2)
            self.assertIs(frames[0], frames[2])
            ordered = Sequence((self.blue, self.red), fixed_size=size)
            self.assertEqual(cache.prepare(ordered, stop)[1], [frames[1], frames[0]])
            self.assertEqual(load.call_count, 2)
            Image.new('RGB', (21, 61), 'green').save(self.blue)
            cache.prepare(ordered, stop)
            self.assertEqual(load.call_count, 3)
            resized = Sequence(ordered.paths, background='black')
            size, frames, _ = cache.prepare(resized, stop)
            self.assertEqual(size, (21, 61))
            self.assertEqual(load.call_count, 5)
            self.assertEqual(frames[1].getpixel((0, 0)), (0, 0, 0))
            cache.prepare(Sequence(ordered.paths), stop)
            self.assertEqual(load.call_count, 7)
            self.blue.unlink()
            with self.assertRaisesRegex(ValueError, 'blue.png.*복원'):
                cache.prepare(seq, stop)
            stop.set()
            self.assertIsNone(cache.prepare(seq, stop))

    def test_save_rejects_changes_before_and_during_encoding(self):
        from sequence import SourceChanged, source_stamp
        seq = Sequence((self.red, self.blue))
        self.dest.write_bytes(b'keep')
        stamps = tuple(map(source_stamp, seq.paths))
        Image.new('RGB', (25, 25), 'yellow').save(self.red)
        with self.assertRaisesRegex(SourceChanged, 'red.png'):
            seq.save(self.dest, overwrite=True, expected=stamps)
        stamps = tuple(map(source_stamp, seq.paths))

        def replace_source(done, total):
            if done == total:
                Image.new('RGB', (70, 80), 'green').save(self.blue)

        with self.assertRaisesRegex(SourceChanged, 'blue.png'):
            seq.save(self.dest, overwrite=True, expected=stamps, progress=replace_source)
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
