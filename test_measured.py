from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest

from PIL import Image, ImageSequence

from gif_grid import frame_order, save_gif
from guides import detect_measured, viewport


def sheet(xgaps, ygaps, edges, cell=(48, 38), color='white'):
    left, top, right, bottom = edges
    w, h = cell
    size = (left+right+w*(len(xgaps)+1)+sum(xgaps),
            top+bottom+h*(len(ygaps)+1)+sum(ygaps))
    image = Image.new('RGBA', size, color)
    boxes = []
    y = top
    for gap_y in (*ygaps, 0):
        x = left
        for gap_x in (*xgaps, 0):
            box = (x, y, x+w, y+h)
            image.paste((65+len(boxes), 93, 150), box)
            boxes.append(box)
            x += w+gap_x
        y += h+gap_y
    return image, tuple(boxes)


class MeasuredTests(unittest.TestCase):
    def test_independent_widths(self):
        rng = Random(184)
        for i in range(96):
            xgaps = tuple(rng.randint(1, 7) for _ in range(rng.randint(1, 6)))
            ygaps = tuple(rng.randint(1, 7) for _ in range(rng.randint(1, 6)))
            edges = tuple(rng.randrange(8) for _ in range(4))
            image, boxes = sheet(xgaps, ygaps, edges, color='white' if i%2 else 'black')
            with self.subTest(i=i):
                grid = detect_measured(image)
                self.assertIsNotNone(grid)
                self.assertEqual(grid.edges, edges)
                self.assertEqual(grid.gaps(grid.xs), xgaps)
                self.assertEqual(grid.gaps(grid.ys), ygaps)
                self.assertEqual(grid.layout(image.size, *grid.dimensions).boxes, boxes)

    def test_mask_and_gif_cover_exact_content(self):
        image, boxes = sheet((2, 6), (5, 1), (0, 3, 4, 7))
        grid = detect_measured(image)
        self.assertIsNone(grid.uniform())
        layout = grid.layout(image.size, 3, 3)
        mask = viewport(image, layout, (0, 0, *image.size), True)
        for x, y, end_x, end_y in boxes:
            self.assertEqual(mask.getpixel((end_x-1, end_y-1)), image.getpixel((end_x-1, end_y-1)))
            self.assertNotEqual(mask.getpixel((end_x, y)), image.getpixel((end_x, y)))
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'test.gif'
            save_gif(image, layout, frame_order(layout), path)
            with Image.open(path) as gif:
                self.assertEqual(gif.n_frames, len(boxes))
                for box, frame in zip(boxes, ImageSequence.Iterator(gif)):
                    self.assertEqual(frame.convert('RGB').tobytes(), image.crop(box).convert('RGB').tobytes())

    def test_reject_stale_size_and_unreliable_cuts(self):
        image, _ = sheet((2, 6), (5,), (0, 3, 4, 7))
        grid = detect_measured(image)
        with self.assertRaises(ValueError):
            grid.layout((image.width+1, image.height), 2, 3)
        with self.assertRaises(ValueError):
            grid.layout(image.size, 3, 2)
        image.paste('white', (48, 0, 55, image.height))
        self.assertIsNone(detect_measured(image))
