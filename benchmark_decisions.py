"""Measure high-confidence preview + export. Run from the same host on both revisions."""
import argparse
from dataclasses import replace
from math import ceil
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from batch import Job, Settings, process
from preview import PreviewCache, Request
from test_measured import sheet


def measure(folder, count):
    times = []
    settings = Settings(2, 3, 0, 0, 200, 0, 0, False, False, False, True, 'white')
    for i in range(count + 2):
        image, boxes = sheet((2+i%4, 4), (3,), (1, 2, 3, 4), cell=(160+i%9, 130+i%7))
        path = folder / f'{i}.png'
        image.save(path)
        output = 'photos' if i % 2 else 'gif'
        req = Request(path, replace(settings, output=output), (600, 400), (250, 200), True)
        cache = PreviewCache()
        options = dict(decisions=cache.decisions) if hasattr(cache, 'decisions') else {}
        start = perf_counter()
        preview = cache.compute(req)
        job = Job(str(i), path, req.settings, folder, True, None, preview.digest)
        update = process(job, lambda _: None, **options)
        elapsed = 1000 * (perf_counter() - start)
        if not preview.digest or preview.layout.boxes != boxes or update.state != '완료':
            raise RuntimeError((path, preview.warning, update))
        if i >= 2:
            times.append(elapsed)
    print(f'n={count} median={median(times):.2f}ms p95={sorted(times)[ceil(count*.95)-1]:.2f}ms')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--count', type=int, default=60)
    with TemporaryDirectory() as folder:
        measure(Path(folder), parser.parse_args().count)
