"""Measure exact ordered rectangle recovery on local photos, without writing files."""
import argparse
from collections import Counter
from io import BytesIO

from PIL import Image, ImageOps

from guides import assess_collage


LAYOUTS = (
    ((3, 4, 303, 504), (310, 4, 550, 160), (310, 165, 550, 504)),
    ((3, 4, 240, 180), (244, 4, 550, 180), (3, 183, 300, 504), (308, 183, 550, 504)),
)


def evaluate(paths):
    counts = Counter()
    for path in paths:
        with Image.open(path) as source:
            photo = source.convert('RGB')
        for boxes in LAYOUTS:
            for background in ('white', 'black'):
                sheet = Image.new('RGB', (556, 510), background)
                for x, y, right, bottom in boxes:
                    sheet.paste(ImageOps.fit(photo, (right-x, bottom-y)), (x, y))
                with BytesIO() as buffer:
                    sheet.save(buffer, 'JPEG', quality=95)
                    with Image.open(buffer) as jpeg:
                        for label, image in [('lossless', sheet), ('JPEG', jpeg)]:
                            grid = assess_collage(image).grid
                            outcome = 'hold' if grid is None else 'exact' if grid.boxes == boxes else 'different'
                            counts[label, outcome] += 1
    return counts


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('photos', nargs='+')
    print(evaluate(parser.parse_args().photos))
