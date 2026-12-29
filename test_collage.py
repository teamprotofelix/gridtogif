from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from batch import Job, Settings, process
from gif_grid import frame_order
from guides import Confidence, assess_collage, boundary_points, viewport
from preview import PreviewCache, Request


BOXES = ((2, 5, 62, 105), (69, 5, 149, 42), (69, 45, 100, 105), (104, 45, 149, 105))


def collage(background='white'):
    image = Image.new('RGBA', (153, 106), background)
    for color, box in zip(('red', 'blue', 'green', 'orange'), BOXES):
        image.paste(color, box)
    return image


class CollageTests(unittest.TestCase):
    def test_nested_cuts_and_independent_margins(self):
        for background in ('white', 'black', (128, 90, 50, 0)):
            image = collage(background)
            result = assess_collage(image)
            self.assertEqual(result.confidence, Confidence.REVIEW)
            self.assertEqual(result.grid.boxes, BOXES)
            layout = result.grid.layout(image.size)
            self.assertIn((100, 105), boundary_points(layout))
            masked = viewport(image, layout, (0, 0, *image.size), True)
            self.assertEqual(masked.getpixel((61, 104)), image.getpixel((61, 104)))
            self.assertNotEqual(masked.getpixel((62, 104)), image.getpixel((62, 104)))
            with self.assertRaises(ValueError):
                result.grid.layout((151, 110))

    def test_order_and_limits(self):
        image = collage().transpose(Image.Transpose.TRANSPOSE)
        layout = assess_collage(image).grid.layout(image.size)
        self.assertEqual(frame_order(layout, column_first=True), [0, 1, 2, 3])
        self.assertEqual(frame_order(layout, reverse=True, limit=3, pingpong=True), [3, 2, 1, 2])
        with self.assertRaises(ValueError):
            frame_order(layout, limit=5)

    def test_two_rows_with_different_column_boundaries(self):
        image = Image.new('RGB', (100, 80), 'black')
        boxes = ((0, 0, 60, 30), (61, 0, 100, 30), (0, 36, 24, 80), (29, 36, 100, 80))
        for box in boxes:
            image.paste('orange', box)
        layout = assess_collage(image).grid.layout(image.size)
        self.assertEqual(layout.boxes, boxes)
        self.assertEqual(frame_order(layout, column_first=True), [0, 2, 3, 1])

    def test_hold_without_clear_separator_or_with_tiny_fragment(self):
        image = Image.new('RGB', (100, 80), 'blue')
        image.paste('red', (0, 0, 60, 80))
        for x in (None, 10):
            if x:
                image.paste('white', (x, 0, x+2, 80))
            result = assess_collage(image)
            self.assertEqual(result.confidence, Confidence.HOLD)
            self.assertIsNone(result.grid)

    def test_both_outputs_and_preview(self):
        image = collage()
        settings = Settings(3, 3, 0, 0, 120, 0, 0, False, False, False, True,
                            'black', measured=assess_collage(image).grid, output='both')
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / 'test.png'
            image.save(source)
            preview = PreviewCache().compute(Request(source, settings, (300, 300), (300, 300)))
            update = process(Job('1', source, settings, Path(tmp)), lambda _: None)
            self.assertEqual(update.state, '완료', update.error)
            with Image.open(update.result / 'test_animated.gif') as gif:
                self.assertEqual((gif.size, gif.n_frames), ((80, 100), 4))
                for i, box in enumerate(BOXES):
                    gif.seek(i)
                    self.assertEqual(gif.convert('RGB').tobytes(), preview.frames[i].tobytes())
                    with Image.open(update.result / f'test_{i+1:03d}.png') as photo:
                        self.assertEqual(photo.size, image.crop(box).size)
                        self.assertEqual(photo.tobytes(), image.crop(box).tobytes())
                gif.seek(0)
                self.assertEqual(gif.convert('RGB').getpixel((9, 50)), (0, 0, 0))
                self.assertEqual(gif.convert('RGB').getpixel((10, 50)), (255, 0, 0))
            small = replace(settings, max_side=50)
            result = process(Job('2', source, small, Path(tmp)), lambda _: None)
            with Image.open(result.result / 'test_animated.gif') as gif:
                self.assertEqual(gif.size, (40, 50))
                self.assertEqual(gif.convert('RGB').getpixel((4, 25)), (0, 0, 0))

    def test_coloured_separators_and_weak_edges(self):
        for color in ('#663399', '#666666', '#40aabb'):
            result = assess_collage(collage(color))
            self.assertEqual(result.confidence, Confidence.REVIEW)
            self.assertEqual(result.grid.boxes, BOXES)
        image = collage()
        image.paste('white', (2, 5, 62, 7))
        image.putpixel((20, 5), (255, 0, 0, 255))
        self.assertIsNone(assess_collage(image).grid)

    def test_manual_box_limits_and_touching(self):
        from collage_editor import check_box
        boxes = [(0, 0, 30, 40)]
        check_box((60, 40), boxes, (30, 0, 60, 40))
        check_box((60, 40), boxes, (0, 0, 60, 40), 0)
        for invalid in [(-1, 1, 20, 30), (30, 0, 61, 30), (29, 0, 60, 40), (40, 1, 40, 4)]:
            with self.assertRaises(ValueError):
                check_box((60, 40), boxes, invalid)
        with self.assertRaises(ValueError):
            check_box((60, 40), boxes*144, (30, 0, 60, 40))
