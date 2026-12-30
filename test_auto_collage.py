from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from batch import Job, Settings, process, recovery_jobs, snapshot
from guides import Confidence, assess_auto_collage
from test_collage import BOXES, collage
from worklist import GridOverride, Item


class AutoCollageTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.source = self.folder / 'source.png'
        self.settings = Settings(1, 1, 0, 0, 120, 0, 0, False, False, False, True,
                                 'white', output='both')
        self.job = Job('1', self.source, self.settings, self.folder, automatic=True, collage=True)

    def test_high_confidence_for_clear_mixed_rectangles(self):
        for bg in ('white', 'black', '#663399', (10, 20, 30, 0)):
            with self.subTest(bg=bg):
                result = assess_auto_collage(collage(bg))
                self.assertEqual(result.confidence, Confidence.HIGH)
                self.assertEqual(result.grid.boxes, BOXES)

    def test_uncertain_or_missing_cuts_write_nothing(self):
        pair = Image.new('RGB', (101, 60), 'white')
        pair.paste('red', (0, 0, 50, 60))
        pair.paste('blue', (51, 0, 101, 60))
        broken = collage()
        broken.putpixel((72, 44), (230, 30, 20, 255))
        broken.putpixel((72, 43), (230, 30, 20, 255))
        broken.putpixel((72, 42), (230, 30, 20, 255))
        weak = collage()
        weak.paste('#e4e4e4', BOXES[0])
        empty = Image.new('RGB', (101, 60), 'red')
        for image in (pair, broken, weak, empty):
            image.save(self.source)
            update = process(self.job, lambda _: None)
            self.assertIn(update.state, ('보류', '확인 필요'))
            self.assertIsNone(update.result)
            self.assertEqual(list(self.folder.iterdir()), [self.source])

    def test_real_region_count_and_selected_order(self):
        image = collage()
        image.save(self.source)
        job = replace(self.job, settings=replace(self.settings, limit=5))
        self.assertEqual(process(job, lambda _: None).state, '확인 필요')
        job = replace(self.job, settings=replace(self.settings, reverse=True, limit=3, pingpong=True))
        update = process(job, lambda _: None)
        self.assertEqual(update.state, '완료', update.error)
        with Image.open(update.result / 'source_animated.gif') as gif:
            self.assertEqual((gif.size, gif.n_frames), ((80, 100), 4))
        photos = sorted(update.result.glob('*.png'))
        self.assertEqual(len(photos), 3)
        for path, box in zip(photos, reversed(BOXES)):
            with Image.open(path) as photo:
                self.assertEqual(photo.tobytes(), image.crop(box).tobytes())

    def test_recovery_reanalyzes_source_and_keeps_mode(self):
        item = Item(self.source, override=GridOverride(1, 1))
        collage().save(self.source)
        job, = snapshot([item], self.settings, self.folder, automatic=True, collage=True)
        item.job = process(job, lambda _: None).job
        self.assertEqual(item.job.settings.measured.boxes, BOXES)
        Image.new('RGB', (153, 106), 'blue').save(self.source)
        for options in (None, replace(self.settings, output='photos')):
            retry, = recovery_jobs([item], options)
            self.assertTrue(retry.automatic and retry.collage)
            self.assertEqual(process(retry, lambda _: None).state, '보류')
        self.assertEqual(item.override, GridOverride(1, 1))

    def test_verify_real_exports_and_negative_control(self):
        from evaluate_collage import verify_export
        self.assertEqual(verify_export(collage('#663399').convert('RGB'), BOXES), '완료')
        self.assertEqual(verify_export(Image.new('RGB', (60, 60), 'blue'), ()), '보류')

    def test_framed_pair_and_vertical_strip(self):
        from evaluate_collage import verify_export
        for boxes in [((3, 4, 55, 97), (60, 4, 117, 97)),
                      ((2, 3, 118, 23), (2, 26, 118, 57), (2, 62, 118, 96))]:
            for bg in ('white', 'black', '#6953a7'):
                with self.subTest(boxes=boxes, bg=bg):
                    image = Image.new('RGB', (120, 100), bg)
                    for box, color in zip(boxes, ('red', 'blue', 'orange')):
                        image.paste(color, box)
                    self.assertEqual(verify_export(image, boxes), '완료')

    def test_strip_without_full_frame_or_with_ambiguous_gap_requires_review(self):
        for left, top, gap in [(0, 4, 4), (3, 1, 4), (3, 4, 2)]:
            image = Image.new('RGB', (120, 100), 'white')
            image.paste('blue', (left, top, 60, 96))
            image.paste('red', (60+gap, top, 117, 96))
            self.assertEqual(assess_auto_collage(image).confidence, Confidence.REVIEW)

    def test_colour_contrast_uses_observed_background(self):
        image = collage('#808080')
        # Similar luma, but a visible red-green difference from the flat grey.
        image.paste((180, 104, 128), BOXES[0])
        self.assertEqual(assess_auto_collage(image).confidence, Confidence.HIGH)
        image.paste((155, 116, 128), BOXES[0])
        self.assertNotEqual(assess_auto_collage(image).confidence, Confidence.HIGH)
