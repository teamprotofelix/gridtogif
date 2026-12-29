from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from test_measured import sheet
from verify_auto import cases, verify


class AutoRegressionTests(unittest.TestCase):
    def test_synthetic_batch_round_trip(self):
        with TemporaryDirectory() as folder:
            counts = verify(cases([]), Path(folder))
        self.assertEqual(counts, {'완료': 64, '보류': 32})

    def test_jpeg_dividers_round_trip(self):
        def compressed():
            for gap in (7, 9):
                image, boxes = sheet((gap, gap), (gap, gap), (gap,)*4, (49, 39))
                for i, box in enumerate(boxes):
                    image.paste(((70*i)%180+39, 85+i*10, 200-i*15), box)
                data = BytesIO()
                image.convert('RGB').save(data, 'JPEG', quality=85, subsampling=2)
                with Image.open(data) as jpeg:
                    yield jpeg.convert('RGB'), boxes

        with TemporaryDirectory() as folder:
            counts = verify(compressed(), Path(folder), include_photos=True)
        self.assertEqual(counts, {'완료': 2})
