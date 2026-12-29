"""Run automatic batch export against known crops and decode every saved GIF."""
import argparse
from collections import Counter
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from PIL import Image, ImageOps, ImageSequence

from batch import Settings, run_jobs, snapshot
from evaluate_guides import photos, synthetic
from test_measured import sheet
from worklist import WorkList


def cases(paths):
    for dataset in (synthetic(), photos(paths), photos(paths, gapless=True)):
        for image, rows, cols, label in dataset:
            if not label:
                yield image, None
                continue
            outer, gap = label
            dx = (image.width - 2*outer + gap) // cols
            dy = (image.height - 2*outer + gap) // rows
            yield image, tuple((outer+c*dx, outer+r*dy, outer+(c+1)*dx-gap, outer+(r+1)*dy-gap)
                               for r in range(rows) for c in range(cols))

    for path in paths:
        with Image.open(path) as src:
            photo = src.convert('RGB')
        for xg, yg in [((2, 6), (5,)), ((3, 7), (1, 6)), ((6,), (1, 4, 7)), ((2, 8, 4), (5, 3))]:
            for color in ('black', 'white'):
                image, boxes = sheet(xg, yg, (1, 4, 7, 3), (137, 101), color)
                for i, box in enumerate(boxes):
                    tile = ImageOps.fit(photo, (137, 101), centering=((i%3)/2, (i//3)/4))
                    image.paste(tile, box)
                yield image, boxes
                buffer = BytesIO()
                image.convert('RGB').save(buffer, 'JPEG', quality=85)
                with Image.open(buffer) as compressed:
                    yield compressed.convert('RGB'), boxes


def stress_cases(paths):
    """Separate layouts, resolutions and compression levels for unseen inputs."""
    layouts = [
        ((3,), (1, 2), (0, 0, 0, 0), (81, 61)),
        ((4, 3), (7, 3, 6), (8, 1, 3, 5), (113, 83)),
        ((2, 3, 5, 4), (3,), (6, 3, 2, 0), (73, 93)),
        ((0, 0), (0, 0), (0, 0, 0, 0), (99, 83)),
    ]
    for path in paths:
        with Image.open(path) as image:
            source = image.convert('RGB')
        yield source, None
        for xg, yg, edges, cell in layouts:
            colors = ('black', 'white') if any(xg) else ('black',)
            for color in colors:
                image, boxes = sheet(xg, yg, edges, cell, color)
                for i, box in enumerate(boxes):
                    tile = ImageOps.fit(source, cell, centering=((i%4)/3, (i%5)/4))
                    image.paste(tile, box)
                expected = boxes if any(xg) else None
                rgb = image.convert('RGB')
                yield rgb, expected
                for quality in (70, 88, 95):
                    buffer = BytesIO()
                    rgb.save(buffer, 'JPEG', quality=quality)
                    with Image.open(buffer) as compressed:
                        yield compressed.convert('RGB'), expected


def verify_frames(source, path, boxes):
    index = 0
    with Image.open(path) as gif:
        for frame in ImageSequence.Iterator(gif):
            repeats, remainder = divmod(frame.info['duration'], 200)
            if remainder or not repeats or index+repeats > len(boxes):
                raise AssertionError(f'{path.name}: incorrect frame timing')
            # The encoder coalesces identical consecutive frames.
            for _ in range(repeats):
                expected = source.crop(boxes[index]).convert('RGB').quantize(
                    colors=256, method=Image.Quantize.MEDIANCUT).convert('RGB')
                if frame.size != expected.size or frame.convert('RGB').tobytes() != expected.tobytes():
                    raise AssertionError(f'{path.name}: incorrect crop or order at frame {index}')
                index += 1
    if index != len(boxes):
        raise AssertionError(f'{path.name}: missing frames')


def verify(dataset, directory, *, include_photos=False):
    work = WorkList()
    expected = {}
    for index, (image, boxes) in enumerate(dataset):
        # Preserve the exact decoded pixels, including JPEG artifacts.
        path = directory / f'{index}.png'
        image.save(path)
        expected[path.resolve()] = boxes
    work.add(expected)
    settings = Settings(3, 3, 0, 0, 200, 0, 0, False, False, False, True, 'white',
                        output='both' if include_photos else 'gif')
    jobs = snapshot(work.checked, settings, directory, automatic=True)
    counts = Counter()

    def check(update):
        if update.state == '처리 중':
            return
        job = update.job
        boxes = expected.pop(job.path)
        counts[update.state] += 1
        if update.state == '완료':
            with Image.open(job.path) as source:
                if not boxes or job.settings.plan(source)[0].boxes != boxes:
                    raise AssertionError(f'{job.path.name}: incorrect grid')
                gif = update.result
                if include_photos:
                    gif = update.result / f'{job.path.stem}_animated.gif'
                    if len(list(update.result.iterdir())) != len(boxes)+1:
                        raise AssertionError(f'{job.path.name}: unexpected photo count')
                    for n, box in enumerate(boxes, 1):
                        with Image.open(update.result / f'{job.path.stem}_{n:03d}.png') as tile:
                            target = source.crop(box).convert('RGBA')
                            if tile.size != target.size or tile.tobytes() != target.tobytes():
                                raise AssertionError(f'{job.path.name}: incorrect PNG {n}')
                verify_frames(source, gif, boxes)
        elif update.state not in ('보류', '확인 필요') or (not boxes and update.state != '보류'):
            raise AssertionError(f'{job.path.name}: {update.state} {update.error}')

    run_jobs(jobs, check, Event())
    outputs = list(directory.glob('*_photos*' if include_photos else '*.gif'))
    if expected or len(outputs) != counts['완료'] or list(directory.glob('.gridgif-*')):
        raise AssertionError('Missing jobs or unexpected output files')
    return counts


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', nargs='*', help='Optional local photo files')
    parser.add_argument('--stress', action='store_true', help='Run 29 additional cases per image instead')
    parser.add_argument('--photos', action='store_true', help='Also export and verify every PNG crop')
    args = parser.parse_args()
    if args.stress and not args.paths:
        parser.error('--stress requires at least one local image')
    dataset = stress_cases(args.paths) if args.stress else cases(args.paths)
    with TemporaryDirectory() as folder:
        print(verify(dataset, Path(folder), include_photos=args.photos))
