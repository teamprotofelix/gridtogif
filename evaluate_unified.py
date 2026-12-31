"""Score ordered, half-open reference boxes on local, source-separated sheets."""
import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from batch import Job, Settings, process
from gif_grid import MeasuredGrid, load_image, make_frame, validate_output
from guides import Confidence, assess_unified
from preview import PreviewCache, Request


def cases_for(cases, split):
    groups = {}
    for case in cases:
        group = case['split']
        if group not in ('dev', 'validation'):
            raise ValueError('Unknown split')
        for key in [('source', case['source']), ('file', case['file'])]:
            if groups.setdefault(key, group) != group:
                raise ValueError(f'Overlapping sets: {key}')
    return [case for case in cases if case['split'] == split]


def score(result, expected, size):
    grid = result.grid
    actual = ()
    if grid:
        dims = grid.dimensions if isinstance(grid, MeasuredGrid) else ()
        actual = grid.layout(size, *dims).boxes
    error = None
    if expected and len(actual) == len(expected):
        error = max(abs(a-b) for box, ref in zip(actual, expected) for a, b in zip(box, ref))
    if result.confidence is Confidence.HIGH:
        status = 'correct' if error is not None and error <= 2 else 'wrong'
    else:
        status = result.confidence.name.lower()
    return dict(status=status, max_error=error, boxes=actual)


def verify_exports(path, image, boxes):
    """Exercise the actual two automatic job modes and decode every output."""
    with TemporaryDirectory() as folder:
        for mode in ('photos', 'gif'):
            settings = Settings(1, 1, 0, 0, 200, 0, 160, False, False, False, True,
                                'white', output=mode)
            preview = PreviewCache().compute(Request(path, settings, (400, 400), (200, 200),
                                                     automatic=True))
            update = process(Job('eval', path, settings, Path(folder), True, None), lambda _: None)
            if update.state != '완료':
                raise ValueError((path, update.state, update.error))
            layout, order = update.job.settings.plan(image)
            if not preview.digest or preview.layout != layout or preview.order != order:
                raise ValueError((path, mode, 'preview mismatch'))
            if layout.boxes != boxes or list(order) != list(range(len(boxes))):
                raise ValueError((path, mode, 'order'))
            if mode == 'photos':
                if len(update.photo_paths) != len(boxes):
                    raise ValueError((path, 'count'))
                for photo, box in zip(update.photo_paths, boxes):
                    with Image.open(photo) as tile:
                        crop = image.crop(box)
                        if tile.size != crop.size or tile.convert("RGBA").tobytes() != crop.tobytes():
                            raise ValueError((path, photo.name))
            else:
                size = validate_output(layout, order, 200, 160)
                with Image.open(update.result) as gif:
                    if gif.size != size:
                        raise ValueError((path, 'size'))
                    # Consecutive identical frames share one GIF delay.
                    # Verify every 200 ms slot against its original crop.
                    slot = 0
                    for i in range(gif.n_frames):
                        gif.seek(i)
                        count, remainder = divmod(gif.info['duration'], 200)
                        if remainder or not count or slot + count > len(boxes):
                            raise ValueError((path, i, 'duration'))
                        actual = gif.convert('RGB').tobytes()
                        for box in boxes[slot:slot+count]:
                            frame = make_frame(image, box, size, 'white',
                                               canvas=layout.size if layout.irregular else None)
                            if actual != frame.quantize(256).convert('RGB').tobytes():
                                raise ValueError((path, slot))
                            slot += 1
                    if slot != len(boxes):
                        raise ValueError((path, 'missing frames'))


def evaluate(manifest, split, verify=False):
    cases = cases_for(json.loads(manifest.read_text(encoding='utf-8')), split)
    rows = []
    for case in cases:
        path = manifest.parent / case['file']
        with load_image(path) as image:
            row = score(assess_unified(image), case['boxes'], image.size)
            if verify and row['status'] in ('correct', 'wrong'):
                verify_exports(path, image, row['boxes'])
            rows.append(dict(file=case['file'], expected=case['boxes'], **row))
    return dict(counts=dict(Counter(r['status'] for r in rows)), cases=rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('split', choices=['dev', 'validation'])
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    print(json.dumps(evaluate(args.manifest, args.split, args.verify), ensure_ascii=False, indent=2))
