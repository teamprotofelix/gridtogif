"""Portable review data. A document never supplies a path to open."""
from dataclasses import asdict
import json
import os

from PIL import Image

from batch import pixel_digest
from gif_grid import Collage, MeasuredGrid, grid_layout, load_image, staged_output
from worklist import GridOverride


MAX_BYTES = 8 * 1024 * 1024
SUFFIX = '.gridreview.json'


def _coordinates(values, length):
    if len(values) != length or any(type(v) is not int or v < 0 for v in values):
        raise ValueError
    return tuple(values)


def _spans(values, limit):
    if not 2 <= len(values) <= 12:
        raise ValueError
    spans = tuple(_coordinates(pair, 2) for pair in values)
    previous = 0
    for start, end in spans:
        if not previous <= start < end <= limit:
            raise ValueError
        previous = end
    if not MeasuredGrid.near_equal(spans):
        raise ValueError
    return spans


def _decode_override(data):
    measured = data['measured']
    if measured is None:
        grid = GridOverride(**data)
        if grid.rows is None:
            raise ValueError
        return grid
    size = _coordinates(measured['source_size'], 2)
    if 'boxes' in measured:
        if not 1 <= len(measured['boxes']) <= 144:
            raise ValueError
        boxes = []
        for values in measured['boxes']:
            x, y, r, b = _coordinates(values, 4)
            if not (x < r <= size[0] and y < b <= size[1]):
                raise ValueError
            if any(x < right and left < r and y < bottom and top < b
                   for left, top, right, bottom in boxes):
                raise ValueError
            boxes.append((x, y, r, b))
        geometry = Collage(size, tuple(boxes))
    else:
        geometry = MeasuredGrid(size, _spans(measured['xs'], size[0]),
                                _spans(measured['ys'], size[1]))
    return GridOverride(**{**data, 'measured': geometry})


def save_reviews(path, items):
    if not path.name.lower().endswith(SUFFIX):
        raise ValueError(f'파일 이름은 {SUFFIX}로 끝나야 합니다.')
    entries = {}
    for item in items:
        key = item.path.name, item.review_digest.hex()
        data = asdict(item.override)
        if key in entries and entries[key] != data:
            raise ValueError('이름과 이미지가 같은 파일의 보정이 서로 다릅니다. 따로 저장하세요.')
        entries[key] = data
    if not entries:
        raise ValueError('저장할 검토 정보가 없습니다.')
    records = [dict(name=name, digest=digest, grid=data) for (name, digest), data in entries.items()]
    raw = json.dumps(dict(version=1, reviews=records), ensure_ascii=False).encode()
    if len(raw) > MAX_BYTES:
        raise ValueError('검토 파일이 8MB를 초과합니다. 대상을 나눠 저장하세요.')
    with staged_output(path.parent) as temp:
        temp.write_bytes(raw)
        os.replace(temp, path)
    return len(entries)


def load_reviews(path):
    with path.open('rb') as stream:
        raw = stream.read(MAX_BYTES+1)
    if len(raw) > MAX_BYTES:
        raise ValueError('검토 파일이 8MB를 초과합니다.')
    try:
        doc = json.loads(raw.decode('utf-8'))
        if type(doc['version']) is not int or doc['version'] != 1 or not isinstance(doc['reviews'], list):
            raise ValueError
        records = {}
        for entry in doc['reviews']:
            name = entry['name']
            if not isinstance(name, str) or not name or '/' in name or '\\' in name:
                raise ValueError
            digest = bytes.fromhex(entry['digest'])
            if len(digest) != 32 or (name, digest) in records:
                raise ValueError
            records[name, digest] = _decode_override(entry['grid'])
        if not records:
            raise ValueError
        return records
    except (KeyError, TypeError, ValueError, RecursionError) as exc:
        raise ValueError('손상되었거나 지원하지 않는 검토 파일입니다.') from exc


def match_reviews(path, sources):
    """Resolve only caller-selected files. Return a complete plan before changing UI state."""
    records = load_reviews(path)
    names = {name for name, _ in records}
    matches = {}
    failed = 0
    for key, source in sources:
        if source.name not in names:
            continue
        try:
            with load_image(source) as image:
                digest = pixel_digest(image)
                grid = records.get((source.name, digest))
                if grid is None:
                    continue
                if grid.measured:
                    if grid.measured.source_size != image.size:
                        raise ValueError
                else:
                    grid_layout(*image.size, grid.rows, grid.cols, grid.outer, grid.gutter)
                matches[key] = grid, digest
        except (OSError, ValueError, MemoryError, SyntaxError, Image.DecompressionBombError):
            failed += 1
    return matches, failed
