"""Recreate the PR35 development pairs and reserve separate unseen scenes."""
import argparse
import json
from pathlib import Path
from random import Random

from PIL import Image

from generate_evaluation import scene


def pair(folder, seed, index, split, jpeg):
    source = f'{seed}-{index}'
    rng = Random(source)
    w, h = rng.randint(380, 540), rng.randint(320, 440)
    x, y = rng.randint(w//3, w*2//3), rng.randint(h//3, h*2//3)
    gap = rng.randint(3, 9)
    boxes = [(0, 0, x, y), (x+gap, 0, w, y),
             (0, y+gap, x, h), (x+gap, y+gap, w, h)]
    if index % 3 == 1:
        boxes = [(0, 0, x, h), boxes[1], boxes[3]]
    elif index % 3 == 2:
        boxes = [(0, 0, w, y), *boxes[2:]]
    for kind in ('view', 'photos'):
        color = ('#1c1c1c', 'white', '#936040', '#888888')[index % 4]
        sheet = Image.new('RGB', (w, h), color)
        # Keep RNG consumption identical to both historical benchmarks.
        sky = scene((w, h), rng)
        for box in boxes:
            a, b, c, d = box
            tile = sky.crop(box) if kind == 'view' else scene((c-a, d-b), rng)
            sheet.paste(tile, box)
        suffix = '.jpg' if jpeg or index % 2 == 0 else '.png'
        name = f'{kind}-{index}{suffix}'
        sheet.save(folder / name, quality=85)
        yield dict(source=f'{source}-{kind}', group=source, split=split,
                   file=f'{folder.name}/{name}', boxes=boxes if kind == 'photos' else [])


def generate(folder, seed):
    if not seed or seed in ('controls32', 'fresh35'):
        raise ValueError('Choose a distinct validation seed')
    folder.mkdir()
    cases = []
    for label, key, indices, split, jpeg in (
            ('old60', 'controls32', range(30, 60), 'dev', False),
            ('fresh120', 'fresh35', range(60), 'dev', True),
            ('reserved', seed, range(30), 'validation', True)):
        target = folder / label
        target.mkdir()
        for i in indices:
            cases.extend(pair(target, key, i, split, jpeg))
    (folder / 'cases.json').write_text(json.dumps(cases, indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--seed', required=True, help='new non-secret validation seed')
    args = parser.parse_args()
    generate(args.folder, args.seed)
