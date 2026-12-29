from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from batch import Job, Settings, process
from gif_grid import publish_new
from presets import Preset, load_presets, save_preset
from test_measured import sheet


class PhotoTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.source = self.folder / '사진.png'
        self.image, self.boxes = sheet((3, 3), (3,), (1, 1, 1, 1))
        self.image.save(self.source)
        self.settings = Settings(2, 3, 1, 3, 120, 0, 24, False, False, True, True,
                                 'white', output='photos')
        self.updates = []

    def export(self, **kwargs):
        job = Job('item', self.source, replace(self.settings, **kwargs), self.folder)
        return process(job, self.updates.append)

    def test_png_alpha_order_and_original_size(self):
        self.image.putpixel((self.boxes[-1][0], 1+self.boxes[-1][1]), (123, 45, 67, 0))
        self.image.save(self.source)
        before = self.source.read_bytes()
        result = self.export(column_first=True, reverse=True, limit=4)
        self.assertEqual(result.state, '완료', result.error)
        self.assertEqual(self.source.read_bytes(), before)
        self.assertEqual(len(list(result.result.iterdir())), 4)
        for n, index in enumerate((5, 2, 4, 1), 1):
            with Image.open(result.result / f'사진_{n:03d}.png') as photo:
                self.assertEqual(photo.size, (48, 38))
                self.assertEqual(photo.tobytes(), self.image.crop(self.boxes[index]).tobytes())
        self.assertEqual([u.frame for u in self.updates], [1, 2, 3, 4])

    def test_both_keeps_photos_and_gif_independent(self):
        result = self.export(output='both')
        self.assertEqual(len(list(result.result.glob('*.png'))), 6)
        with Image.open(result.result / '사진_001.png') as photo:
            self.assertEqual(photo.size, (48, 38))
        with Image.open(result.result / '사진_animated.gif') as gif:
            self.assertEqual(gif.size, (24, 19))
            self.assertEqual(gif.n_frames, 10)
        self.assertEqual([(u.frame, u.total) for u in self.updates], [(n, 16) for n in range(1, 17)])

    def test_jpg_background_quality_and_collision(self):
        self.image.paste((10, 80, 130, 0), self.boxes[0])
        self.image.save(self.source)
        tables = []
        for quality, background, expected in [(95, 'white', 255), (70, 'black', 0)]:
            result = self.export(photo_format='JPG', quality=quality, background=background)
            self.assertEqual(len(list(result.result.glob('*.jpg'))), 6)
            with Image.open(result.result / '사진_001.jpg') as photo:
                self.assertEqual((photo.format, photo.size), ('JPEG', (48, 38)))
                # JPEG quantization can move a flat channel by one level.
                for channel in photo.getpixel((12, 12)):
                    self.assertAlmostEqual(channel, expected, delta=2)
                tables.append(photo.quantization)
        self.assertNotEqual(*tables)
        self.assertEqual(result.result.name, '사진_photos_2')
        self.assertTrue((self.folder / '사진_photos' / '사진_001.jpg').is_file())

    def test_concurrent_folder_claims(self):
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.export(), range(2)))
        self.assertEqual(len({r.result for r in results}), 2)
        for result in results:
            self.assertEqual(len(list(result.result.glob('*.png'))), 6)

    def test_encode_and_publish_failure_cleanup(self):
        with patch('batch.write_gif', side_effect=OSError('full')):
            self.assertEqual(self.export(output='both').state, '실패')
        self.assertEqual(list(self.folder.iterdir()), [self.source])

        def fail_second(temp, target):
            if target.stem.endswith('002'):
                raise PermissionError('blocked')
            publish_new(temp, target)

        with patch('batch.publish_new', side_effect=fail_second):
            self.assertEqual(self.export().state, '실패')
        self.assertEqual(list(self.folder.iterdir()), [self.source])

    def test_preset_compatibility_and_validation(self):
        path = self.folder / 'presets.json'
        preset = Preset(replace(self.settings, photo_format='JPG', quality=85), False)
        save_preset(path, '사진', preset)
        self.assertEqual(load_presets(path)['사진'], preset)
        old = json.loads(path.read_text(encoding='utf-8'))
        for key in ('output', 'photo_format', 'quality'):
            del old['presets']['사진']['settings'][key]
        path.write_text(json.dumps(old), encoding='utf-8')
        self.assertEqual(load_presets(path)['사진'].settings.output, 'gif')
        for change in [dict(output='bad'), dict(photo_format='BMP'), dict(quality=0),
                       dict(quality=101), dict(quality=True)]:
            with self.assertRaises(ValueError):
                replace(self.settings, **change)
