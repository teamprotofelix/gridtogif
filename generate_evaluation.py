"""Build independent procedural fixtures for the automatic split benchmark."""
import argparse
import json
from pathlib import Path
from random import Random

from PIL import Image, ImageDraw

GROUPS = ('square', 'portrait', 'landscape', 'flush', 'tee', 'nested',
          'single', 'window', 'shelves', 'tiles')


def scene(size, rng):
    """Each panel has its own sky, sun, horizon and mountain contours."""
    w, h = size
    color = lambda: tuple(rng.randrange(25, 225) for _ in range(3))
    sky = color()
    image = Image.new('RGB', size)
    draw = ImageDraw.Draw(image)
    for y in range(h):
        draw.line((0, y, w, y), tuple(min(255, c + y * 75 // h) for c in sky))
    x, y = rng.randrange(w), rng.randrange(h // 2)
    radius = rng.randint(5, max(6, min(size) // 5))
    draw.ellipse((x-radius, y-radius, x+radius, y+radius), fill='#fff1b3')
    for level in (3, 5, 7):
        ridge = [(i*w//10, (level+rng.random()*2)*h/10) for i in range(11)]
        draw.polygon([(0, h), *ridge, (w, h)], fill=color())
    return image


def fixture(group, index):
    rng = Random(f'grid30/{group}/{index}')
    w, h = rng.randrange(360, 481), rng.randrange(360, 481)
    if group == 'square':
        h = w
    elif group == 'portrait':
        h += 220
    elif group == 'landscape':
        w += 220
    color = ('white', '#202020', '#f1c985', '#8eaaca', '#eeeeee')[index % 5]
    gap = 0 if group == 'flush' else rng.randint(2, 10)
    if group in ('single', 'window', 'shelves', 'tiles'):
        image = scene((w, h), rng)
        draw = ImageDraw.Draw(image)
        if group == 'tiles':
            draw.rectangle((0, 0, w, h), fill=color)
            for x in range(0, w, 80):
                for y in range(0, h, 80):
                    shade = rng.randrange(150, 190)
                    draw.rectangle((x, y, x+76, y+76), fill=(shade, shade, shade))
        if group in ('window', 'shelves'):
            for y in range(h//3, h, h//3):
                draw.line((0, y, w, y), fill=color, width=gap)
                if group == 'shelves':
                    for x in range(10, w-36, 38):
                        draw.rectangle((x, y-rng.randint(25, 75), x+30, y-gap), fill='#8d4736')
            if group == 'window':
                draw.line((w//2, 0, w//2, h), fill=color, width=gap)
        return image, []

    image = Image.new('RGB', (w, h), color)
    edge = rng.randrange(12) if gap else 0
    rows = 3 if group == 'portrait' else 2
    cols = 3 if group == 'landscape' else 2
    dx = gap
    dy = rng.randrange(1, 13) if gap else 0
    xs = [edge + (w-2*edge+dx)*i//cols for i in range(cols+1)]
    ys = [edge + (h-2*edge+dy)*i//rows for i in range(rows+1)]
    boxes = [(x, y, right-dx, bottom-dy) for y, bottom in zip(ys, ys[1:])
             for x, right in zip(xs, xs[1:])]
    if group in ('tee', 'nested'):
        boxes = [(edge, edge, w-edge, ys[1]-dy), *boxes[2:]]
        if group == 'nested':
            x, y, right, bottom = boxes.pop()
            mid = (y+bottom)//2
            boxes.extend([(x, y, right, mid), (x, mid+dx, right, bottom)])
    for a, b, c, d in boxes:
        image.paste(scene((c-a, d-b), rng), (a, b))
    return image, boxes


def generate(folder, *, cohort=0):
    folder.mkdir(parents=True, exist_ok=False)
    cases = []
    for group in GROUPS:
        for index in range(10):
            index += 10 * cohort
            image, boxes = fixture(group, index)
            source = f'{group}-{index}'
            name = source + ('.png' if index % 2 == 0 else '.jpg')
            image.save(folder / name, quality=85)
            cases.append(dict(source=source, file=name, boxes=boxes,
                              split='dev' if index % 10 < 6 else 'validation'))
    (folder / 'cases.json').write_text(json.dumps(cases, indent=2), encoding='utf-8')


def generate_pairs(folder, *, cohort=0):
    """Match each obstructed view with a collage of the same geometry."""
    folder.mkdir(parents=True, exist_ok=False)
    cases = []
    for index in range(cohort*30, (cohort+1)*30):
        rng = Random(f'controls32-{index}')
        w, h = rng.randint(380, 540), rng.randint(320, 440)
        x, y = rng.randint(w//3, w*2//3), rng.randint(h//3, h*2//3)
        gap = rng.randint(3, 9)
        boxes = [(0, 0, x, y), (x+gap, 0, w, y), (0, y+gap, x, h), (x+gap, y+gap, w, h)]
        if index % 3 == 1:
            boxes = [(0, 0, x, h), boxes[1], boxes[3]]
        if index % 3 == 2:
            boxes = [(0, 0, w, y), *boxes[2:]]
        for group in ('view', 'photos'):
            color = ['#1c1c1c', 'white', '#936040', '#888888'][index % 4]
            sheet = Image.new('RGB', (w, h), color)
            background = scene((w, h), rng)
            for box in boxes:
                a, b, c, d = box
                panel = background.crop(box) if group == 'view' else scene((c-a, d-b), rng)
                sheet.paste(panel, box)
            source = f'{group}-{index}'
            filename = source + ('.png' if index % 2 else '.jpg')
            sheet.save(folder / filename, quality=85)
            cases.append(dict(source=source, file=filename, boxes=boxes if group == 'photos' else [],
                              split='validation' if cohort else 'dev'))
    (folder / 'cases.json').write_text(json.dumps(cases, indent=2), encoding='utf-8')


def generate_stacks(folder, *, cohort=0):
    """One large strip and a nested stack of three or four photographs."""
    folder.mkdir(parents=True, exist_ok=False)
    cases = []
    for index in range(48*cohort, 48*(cohort+1)):
        rng = Random(f'multi38-{index}')
        w, h = rng.randrange(620, 741), rng.randrange(640, 781)
        row, col = rng.randrange(200, 280), rng.randrange(230, 360)
        gap = rng.randint(5, 11)
        sheet = Image.new('RGB', (w, h), rng.choice(['#eeeeee', '#242424', '#916143', 'white']))
        boxes = [(0, 0, w, row), (0, row+gap, col, h)]
        count = 3+(index//2)%2
        for i in range(count):
            top = row+gap+(h-row)*i//count
            end = row+(h-row)*(i+1)//count
            boxes.append((col+gap, top, w, end))
        for a, b, c, d in boxes:
            sheet.paste(scene((c-a, d-b), rng), (a, b))
        if index % 2:
            sheet = sheet.transpose(Image.Transpose.TRANSPOSE)
            boxes = sorted(((y, x, b, r) for x, y, r, b in boxes),
                           key=lambda rect: (rect[1], rect[0]))
        name = f'stack-{index}' + ('.png' if index % 8 < 4 else '.jpg')
        sheet.save(folder / name, quality=88)
        cases.append(dict(file=name, boxes=boxes, source=name,
                          split='dev' if index % 48 < 24 else 'validation'))
    (folder / 'cases.json').write_text(json.dumps(cases, indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--cohort', type=int, choices=range(100), metavar='0..99', default=0)
    kind = parser.add_mutually_exclusive_group()
    kind.add_argument('--stacks', action='store_true', help='five and six-panel nested sheets')
    kind.add_argument('--pairs', action='store_true', help='paired window and collage controls')
    args = parser.parse_args()
    builder = generate_stacks if args.stacks else generate_pairs if args.pairs else generate
    builder(args.folder, cohort=args.cohort)
