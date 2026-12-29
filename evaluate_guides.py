"""Reproducible grid experiment. Optional photo paths are read locally only."""
import argparse
from collections import Counter
from io import BytesIO
from random import Random

from PIL import Image, ImageDraw, ImageOps

from guides import Confidence, assess_grid, detect_grid, suggest


def synthetic():
    rng = Random(1741)
    for i in range(96):
        rows, cols = rng.randint(2, 5), rng.randint(2, 5)
        w, h = rng.randint(40, 105), rng.randint(40, 105)
        outer, gap = rng.randrange(10), rng.randint(1, 9)
        kind = i % 6
        if kind in (4, 5):
            outer = gap = 0
        size = (2*outer + cols*w + (cols-1)*gap, 2*outer + rows*h + (rows-1)*gap)
        color = (12, 16, 20) if kind % 2 == 0 else (248, 248, 245)
        image = Image.new('RGB', size, color)
        draw = ImageDraw.Draw(image)
        for r in range(rows):
            for c in range(cols):
                x, y = outer+c*(w+gap), outer+r*(h+gap)
                fill = tuple(rng.randint(55, 205) for _ in range(3))
                draw.rectangle((x, y, x+w-1, y+h-1), fill)
                if kind >= 2:
                    for p in range(0, w-5, 11):
                        draw.line((x+p, y, x+p+4, y+h-1), fill=(55, 75, 115), width=2)
        if kind == 5:
            # Continuous, repeated stripes unrelated to the specified grid.
            for x in range(3, size[0], 13):
                draw.line((x, 0, x, size[1]-1), (240, 240, 240), width=2)
        yield image, rows, cols, (outer, gap) if gap else None


def photos(paths, *, gapless=False):
    """Holdout with photo crops, unmodified negatives and JPEG compression."""
    for path in paths:
        with Image.open(path) as src:
            photo = ImageOps.exif_transpose(src).convert('RGB')
        if not gapless:
            yield photo, 3, 3, None
        for rows, cols, outer, gap in [(2, 3, 0, 3), (3, 3, 5, 6), (4, 2, 8, 2), (3, 4, 3, 9)]:
            if gapless:
                outer = gap = 0
            for color in (('black',) if gapless else ('black', 'white')):
                w, h = 137, 101
                size = (cols*(w+gap)-gap+2*outer, rows*(h+gap)-gap+2*outer)
                sheet = Image.new('RGB', size, color)
                for r in range(rows):
                    for c in range(cols):
                        tile = ImageOps.fit(photo, (w, h), centering=(c/(cols-1), r/(rows-1)))
                        sheet.paste(tile, (outer+c*(w+gap), outer+r*(h+gap)))
                if gapless:
                    yield sheet, rows, cols, None
                    continue
                yield sheet, rows, cols, (outer, gap)
                buffer = BytesIO()
                sheet.save(buffer, format='JPEG', quality=85)
                with Image.open(buffer) as compressed:
                    yield compressed.convert('RGB'), rows, cols, (outer, gap)


def evaluate(cases, *, auto=False):
    total = offers = hits = negatives = false_positives = 0
    for image, rows, cols, expected in cases:
        total += 1
        guess = detect_grid(image) if auto else suggest(image.convert('RGBA'), rows, cols)
        negatives += expected is None
        if guess is not None:
            offers += 1
            if expected is None:
                false_positives += 1
            elif auto:
                hits += guess == (rows, cols, *expected)
            elif max(abs(a-b) for a, b in zip(guess, expected)) <= 1:
                hits += 1
    return total, offers, hits, negatives, false_positives


def evaluate_confidence(cases):
    """Count all proposals, including unexpected nonuniform cuts."""
    counts = Counter()
    for image, rows, cols, expected in cases:
        result = assess_grid(image)
        counts[result.confidence] += 1
        if result.grid:
            if not expected or result.grid.dimensions != (rows, cols) or result.grid.uniform() != expected:
                counts['wrong'] += 1
    return counts[Confidence.HIGH], counts[Confidence.REVIEW], counts[Confidence.HOLD], counts['wrong']


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('paths', nargs='*')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--confidence', action='store_true', help='Count high, review, held and incorrect grids')
    mode.add_argument('--auto', action='store_true', help='Infer dimensions and require exact matches')
    args = parser.parse_args()
    paths = args.paths
    sets = [('synthetic', synthetic())]
    if paths:
        sets.extend([('photos', photos(paths)), ('gapless', photos(paths, gapless=True))])
    if args.confidence:
        print('set, high, review, held, wrong_proposals')
        for name, cases in sets:
            print(name, *evaluate_confidence(cases))
    else:
        print('set, total, recommended, correct, no_grid, false_positive')
        for name, cases in sets:
            print(name, *evaluate(cases, auto=args.auto))
