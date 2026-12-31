from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import SimpleQueue
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from PIL import Image

from thumbnails import Thumbnail, export_thumbnails, folder_sources


class ThumbnailTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = self.folder / '여행.봄.png'
        Image.new('RGBA', (640, 360), (15, 40, 80, 0)).save(self.path)

    def test_png_collision_no_upscale_and_alpha(self):
        original = self.path.read_bytes()
        settings = Thumbnail()
        with ThreadPoolExecutor(2) as pool:
            outputs = list(pool.map(lambda _: settings.save(self.path, self.folder), range(2)))
        self.assertEqual({p.name for p, size in outputs}, {'여행.봄_thumbnail.png', '여행.봄_thumbnail_2.png'})
        for p, size in outputs:
            self.assertEqual(size, (320, 180))
            with Image.open(p) as image:
                self.assertEqual(image.size, size)
                self.assertEqual(image.getpixel((10, 10))[3], 0)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(folder_sources(self.folder), [self.path])
        self.assertEqual(Thumbnail(800).save(self.path, self.folder)[1], (640, 360))

    def test_exif_rotation_and_jpg_background(self):
        path = self.folder / 'rotated.jpg'
        exif = Image.Exif()
        exif[274] = 6
        Image.new('RGB', (160, 80), 'red').save(path, exif=exif)
        self.assertEqual(Thumbnail(80).save(path, self.folder)[1], (40, 80))
        output, size = Thumbnail(160, 'JPG').save(self.path, self.folder)
        with Image.open(output) as photo:
            self.assertEqual((photo.format, size), ('JPEG', (160, 90)))
            self.assertEqual(photo.getpixel((0, 0)), (255, 255, 255))

    def test_failure_continues_and_stop(self):
        queue, stop = SimpleQueue(), Event()
        export_thumbnails(Thumbnail(), [self.folder/'missing.png', self.path], self.folder, stop, queue)
        self.assertIsNone(queue.get_nowait()[1])
        self.assertTrue(queue.get_nowait()[1].is_file())
        stop.set()
        export_thumbnails(Thumbnail(), [self.path], self.folder, stop, queue)
        self.assertTrue(queue.empty())
        with patch('thumbnails.publish_new', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                Thumbnail().save(self.path, self.folder)
        self.assertFalse(list(self.folder.glob('*.tmp')))

    def test_batch_skips_claimed_numbers_without_overwriting(self):
        from thumbnails import publish_new
        existing = self.folder / '여행.봄_thumbnail_2.png'
        existing.write_bytes(b'keep')
        queue = SimpleQueue()
        with patch('thumbnails.publish_new', wraps=publish_new) as publish:
            export_thumbnails(Thumbnail(), [self.path]*8, self.folder, Event(), queue)
        self.assertEqual(publish.call_count, 9)
        self.assertEqual(existing.read_bytes(), b'keep')
        self.assertEqual(len({queue.get_nowait()[1] for _ in range(8)}), 8)

    def test_invalid_settings(self):
        for limit in (0, -1, 4097):
            with self.assertRaises(ValueError):
                Thumbnail(limit)
        with self.assertRaises(ValueError):
            Thumbnail(320, 'GIF')
