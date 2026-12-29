"""Grid geometry and GIF encoding, independent of the GUI."""
from dataclasses import dataclass
from pathlib import Path
import os
import tempfile
from PIL import Image, ImageOps


@dataclass(frozen=True)
class Layout:
    boxes: tuple
    size: tuple
    remainder: tuple
    rows: int
    cols: int


def load_image(path):
    with Image.open(path) as source:
        if getattr(source, 'n_frames', 1) != 1:
            raise ValueError('정지 이미지(스프라이트 시트)를 선택하세요.')
        return ImageOps.exif_transpose(source).convert('RGBA')


def grid_layout(width, height, rows, cols, outer=0, gutter=0):
    if not (1 <= rows <= 12 and 1 <= cols <= 12):
        raise ValueError('행과 열은 각각 1~12 사이여야 합니다.')
    if outer < 0 or gutter < 0:
        raise ValueError('테두리와 간격은 0 이상이어야 합니다.')
    aw = width - 2 * outer - (cols - 1) * gutter
    ah = height - 2 * outer - (rows - 1) * gutter
    if aw < cols or ah < rows:
        raise ValueError('테두리 또는 간격이 너무 큽니다. 각 셀은 최소 1px이어야 합니다.')
    cw, rw = divmod(aw, cols)
    ch, rh = divmod(ah, rows)
    boxes = tuple((outer+c*(cw+gutter), outer+r*(ch+gutter),
                   outer+c*(cw+gutter)+cw, outer+r*(ch+gutter)+ch)
                  for r in range(rows) for c in range(cols))
    return Layout(boxes, (cw, ch), (rw, rh), rows, cols)


def frame_order(layout, column_first=False, reverse=False, limit=0, pingpong=False):
    seq = ([r*layout.cols+c for c in range(layout.cols) for r in range(layout.rows)]
           if column_first else list(range(len(layout.boxes))))
    if reverse:
        seq.reverse()
    if limit:
        if not 1 <= limit <= len(seq):
            raise ValueError('사용할 프레임 수가 전체 셀 수를 초과합니다.')
        seq = seq[:limit]
    if pingpong and len(seq) > 2:
        seq += seq[-2:0:-1]
    return seq


def output_size(size, max_side=0):
    if max_side < 0:
        raise ValueError('최대 크기는 0 이상이어야 합니다.')
    if not max_side or max(size) <= max_side:
        return size
    scale = max_side / max(size)
    return tuple(max(1, round(v*scale)) for v in size)


def make_frame(image, box, size, background='white'):
    tile = image.crop(box)
    if tile.size != size:
        tile = tile.resize(size, Image.Resampling.LANCZOS)
    bg = Image.new('RGBA', tile.size, background)
    bg.alpha_composite(tile)
    return bg.convert('RGB')


def save_gif(image, layout, order, path, duration=200, max_side=0,
             infinite=True, background='white', progress=None):
    if not order or any(not 0 <= i < len(layout.boxes) for i in order):
        raise ValueError('유효한 프레임이 없습니다.')
    if not 20 <= duration <= 10000 or duration % 10:
        raise ValueError('프레임 시간은 20~10000ms, 10ms 단위여야 합니다.')
    size = output_size(layout.size, max_side)
    if size[0] * size[1] * len(order) > 160_000_000:
        raise ValueError('프레임이 너무 큽니다. 최대 출력 크기를 줄여 주세요.')
    frames = []
    for n, i in enumerate(order):
        # Use a full 256-color palette for each frame; GIF supports at most 256.
        frames.append(make_frame(image, layout.boxes[i], size, background).quantize(
            colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.FLOYDSTEINBERG))
        if progress:
            progress(n+1, len(order))
    target = Path(path)
    fd, temp = tempfile.mkstemp(prefix='.gridgif-', suffix='.gif', dir=target.parent)
    os.close(fd)
    try:
        options = dict(format='GIF', save_all=True, append_images=frames[1:],
                       duration=duration, disposal=2, optimize=False)
        if infinite:
            options['loop'] = 0
        frames[0].save(temp, **options)
        os.replace(temp, target)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return size
