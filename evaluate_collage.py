"""Measure exact ordered rectangle recovery on local photos, without writing files."""
import argparse
from collections import Counter
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageOps

from batch import Job, Settings, process
from guides import assess_collage


LAYOUTS = (
    ((3, 4, 303, 504), (310, 4, 550, 160), (310, 165, 550, 504)),
    ((3, 4, 240, 180), (244, 4, 550, 180), (3, 183, 300, 504), (308, 183, 550, 504)),
)


STRIPS = (
    ((3, 4, 220, 504), (226, 4, 550, 504)),
    ((3, 4, 550, 136), (3, 141, 550, 320), (3, 328, 550, 504)),
)


def verify_export(image, boxes):
    """Run the real automatic exporter and compare output to known source rectangles."""
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        source = folder / 'sheet.png'
        image.save(source)
        settings = Settings(1, 1, 0, 0, 200, 0, 0, False, False, False, True, 'white', output='both')
        job = Job('test', source, settings, folder, automatic=True, collage=True)
        update = process(job, lambda _: None)
        if update.state in ('확인 필요', '보류'):
            if list(folder.iterdir()) != [source]:
                raise AssertionError('Unexpected files on skipped input')
            return update.state
        if update.state != '완료' or update.job.settings.measured.boxes != boxes:
            raise AssertionError(update.error or 'Incorrect automatic split')
        paths = sorted(update.result.glob('*.png'))
        if len(paths) != len(boxes):
            raise AssertionError('Incorrect photo count')
        size = max(r-x for x, y, r, b in boxes), max(b-y for x, y, r, b in boxes)
        with Image.open(update.result / 'sheet_animated.gif') as gif:
            if gif.n_frames != len(boxes) or gif.size != size:
                raise AssertionError('Incorrect GIF dimensions or count')
            for i, (box, path) in enumerate(zip(boxes, paths)):
                tile = image.crop(box)
                with Image.open(path) as photo:
                    if photo.size != tile.size or photo.tobytes() != tile.convert('RGBA').tobytes():
                        raise AssertionError('Incorrect PNG crop')
                frame = Image.new('RGB', size, 'white')
                frame.paste(tile, ((size[0]-tile.width)//2, (size[1]-tile.height)//2))
                gif.seek(i)
                if gif.convert('RGB').tobytes() != frame.quantize(256).convert('RGB').tobytes():
                    raise AssertionError('Incorrect GIF crop or order')
        return update.state


def evaluate(paths, *, coloured=False, automatic=False, strips=False):
    counts = Counter()
    for path in paths:
        with Image.open(path) as source:
            photo = source.convert('RGB')
        if automatic:
            counts['original', verify_export(photo, ())] += 1
        for boxes in (STRIPS if strips else LAYOUTS):
            backgrounds = ('#6953a7', '#6b8097') if coloured else ('white', 'black')
            for background in backgrounds:
                sheet = Image.new('RGB', (556, 510), background)
                for x, y, right, bottom in boxes:
                    sheet.paste(ImageOps.fit(photo, (right-x, bottom-y)), (x, y))
                with BytesIO() as buffer:
                    sheet.save(buffer, 'JPEG', quality=95)
                    with Image.open(buffer) as jpeg:
                        for label, image in [('lossless', sheet), ('JPEG', jpeg)]:
                            if automatic:
                                counts[label, verify_export(image, boxes)] += 1
                                continue
                            grid = assess_collage(image).grid
                            outcome = 'hold' if grid is None else 'exact' if grid.boxes == boxes else 'different'
                            counts[label, outcome] += 1
    return counts


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('photos', nargs='+')
    parser.add_argument('--coloured', action='store_true', help='Use purple and blue-grey borders')
    parser.add_argument('--automatic', action='store_true', help='Verify GIF and PNG automatic output')
    parser.add_argument('--strips', action='store_true', help='Check framed horizontal pairs and vertical triples')
    args = parser.parse_args()
    print(evaluate(args.photos, coloured=args.coloured, automatic=args.automatic, strips=args.strips))
