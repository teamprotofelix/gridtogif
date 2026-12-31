"""Score ordered, half-open reference boxes on local, source-separated sheets."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from PIL import Image

from batch import Job, Settings, pixel_digest, process
from gif_grid import MeasuredGrid, grid_layout, load_image, make_frame, validate_output
from guides import Confidence, assess_unified
from review_files import load_reviews
from preview import PreviewCache, Request


def cases_for(cases, split):
    groups = {}
    files = set()
    for case in cases:
        group = case['split']
        if group not in ('dev', 'validation'):
            raise ValueError('Unknown split')
        if case['file'] in files:
            raise ValueError('Duplicate file')
        files.add(case['file'])
        for key in [('source', case['source']), ('group', case.get('group', case['source']))]:
            if groups.setdefault(key, group) != group:
                raise ValueError(f'Overlapping sets: {key}')
    return [case for case in cases if case['split'] == split]


def boxes_for(grid, size):
    if not grid:
        return ()
    dims = grid.dimensions if isinstance(grid, MeasuredGrid) else ()
    return grid.layout(size, *dims).boxes


def edge_metrics(actual, expected):
    """Match by unique maximum overlap before attributing any edge errors."""
    if not expected or len(actual) != len(expected):
        return None, None

    def overlap(a, b):
        width = min(a[2], b[2]) - max(a[0], b[0])
        height = min(a[3], b[3]) - max(a[1], b[1])
        return max(0, width) * max(0, height)

    indices = []
    errors = []
    for box in actual:
        areas = [overlap(box, ref) for ref in expected]
        best = max(areas)
        if not best or areas.count(best) != 1:
            return None, None
        index = areas.index(best)
        if index in indices:
            return None, None
        indices.append(index)
        left, top, right, bottom = box
        x, y, end_x, end_y = expected[index]
        errors.append([x-left, y-top, right-end_x, bottom-end_y])
    return indices == list(range(len(expected))), errors


def score(result, expected, size):
    actual = boxes_for(result.grid, size)
    ordered, edges = edge_metrics(actual, expected)
    error = None
    if expected and len(actual) == len(expected):
        error = max(abs(a-b) for box, ref in zip(actual, expected) for a, b in zip(box, ref))
    if result.confidence is Confidence.HIGH:
        status = 'correct' if error is not None and error <= 2 and ordered else 'wrong'
    else:
        status = result.confidence.name.lower()
    offsets = [d for row in edges or [] for d in row]
    return dict(status=status, max_error=error, boxes=actual,
                expected_count=len(expected), actual_count=len(actual), ordered=ordered,
                edges_px=edges, excess_px=max([0, *offsets]) if edges else None,
                lost_px=-min([0, *offsets]) if edges else None)


def reviewed_boxes(records, path, digest, size):
    override = records.get((path.name, digest))
    if not override:
        raise ValueError(f'No matching confirmed review for {path.name}')
    if override.measured:
        return boxes_for(override.measured, size)
    return grid_layout(*size, override.rows, override.cols, override.outer, override.gutter).boxes


def summary(rows):
    sources = defaultdict(list)
    for row in rows:
        sources[row['source']].append(row['status'])
    counts = Counter()
    for statuses in sources.values():
        for status in statuses:
            counts[status] += 1 / len(statuses)
    return dict(files=len(rows), sources=len(sources),
                counts=dict(Counter(row['status'] for row in rows)),
                source_rates={k: v/len(sources) for k, v in counts.items()})


def compare(rows, baseline):
    old = {r['file']: r for r in baseline['cases']}
    if len(old) != len(baseline['cases']) or set(old) != {r['file'] for r in rows}:
        raise ValueError('Different case lists')
    transitions = Counter()
    changed = []
    for row in rows:
        before = old[row['file']]
        if 'expected' not in before:
            raise ValueError('Missing baseline reference')
        for key in ('expected', 'digest', 'source', 'group', 'split'):
            if key in before and before[key] != row[key]:
                raise ValueError(f'Incompatible baseline: {key}')
        transitions[before['status'] + '->' + row['status']] += 1
        if (before['status'] != row['status'] or
                before['boxes'] != [list(b) for b in row['boxes']]):
            changed.append(row['file'])
    return dict(transitions=dict(transitions), changed=changed,
                legacy=any('digest' not in r for r in old.values()))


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


def evaluate(manifest, split, verify=False, *, baseline=None, confirmed_reviews=None):
    cases = cases_for(json.loads(manifest.read_text(encoding='utf-8')), split)
    if confirmed_reviews and split != 'dev':
        raise ValueError('Reviewed files are development examples only')
    records = load_reviews(confirmed_reviews) if confirmed_reviews else {}
    rows = []
    for case in cases:
        path = manifest.parent / case['file']
        with load_image(path) as image:
            digest = pixel_digest(image)
            if case.get('reviewed'):
                expected = [list(b) for b in reviewed_boxes(records, path, digest, image.size)]
            else:
                expected = case['boxes']
            for box in expected:
                if (len(box) != 4 or any(type(v) is not int for v in box)
                        or not 0 <= box[0] < box[2] <= image.width
                        or not 0 <= box[1] < box[3] <= image.height):
                    raise ValueError(f'Invalid reference box in {path.name}')
            trace = []
            start = perf_counter()
            result = assess_unified(image, trace=trace)
            elapsed = (perf_counter() - start) * 1000
            row = score(result, expected, image.size)
            if verify and row['status'] in ('correct', 'wrong'):
                verify_exports(path, image, row['boxes'])
            stages = [dict(stage=stage, confidence=item.confidence.name.lower(),
                           reason=item.reason, boxes=boxes_for(item.grid, image.size),
                           alternative=boxes_for(item.alternative, image.size))
                      for stage, item in trace]
            rows.append(dict(file=case['file'], source=case['source'], split=split,
                             group=case.get('group', case['source']), digest=digest.hex(),
                             expected=expected, elapsed_ms=round(elapsed, 3), stages=stages, **row))
    report = dict(counts=dict(Counter(r['status'] for r in rows)), cases=rows,
                  collages=summary([r for r in rows if r['expected']]),
                  controls=summary([r for r in rows if not r['expected']]))
    if baseline:
        report['comparison'] = compare(rows, json.loads(baseline.read_text(encoding='utf-8')))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('split', choices=['dev', 'validation'])
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--output', type=Path, help='new UTF-8 JSON file')
    parser.add_argument('--confirmed-reviews', type=Path)
    args = parser.parse_args()
    report = evaluate(args.manifest, args.split, args.verify, baseline=args.baseline,
                      confirmed_reviews=args.confirmed_reviews)
    data = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        with args.output.open('x', encoding='utf-8') as output:
            output.write(data)
    else:
        print(data)
