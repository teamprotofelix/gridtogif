"""Grid geometry and GIF encoding, independent of the GUI."""
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import os
import tempfile
from PIL import GifImagePlugin, Image, ImageOps


@dataclass(frozen=True)
class Layout:
    boxes: tuple
    size: tuple
    remainder: tuple
    rows: int | None
    cols: int | None

    @property
    def irregular(self):
        return self.rows is None


@dataclass(frozen=True)
class Collage:
    """Independent rectangles in oriented source coordinates."""
    source_size: tuple[int, int]
    boxes: tuple[tuple[int, int, int, int], ...]

    def description(self):
        return f'직사각형 {len(self.boxes)}개 · 사진은 각 영역의 크기로 저장됩니다.'

    def layout(self, size, rows=None, cols=None):
        if size != self.source_size:
            raise ValueError('원본 크기가 바뀌었습니다. 콜라주를 다시 인식하세요.')
        canvas = (max(r-x for x, y, r, b in self.boxes),
                  max(b-y for x, y, r, b in self.boxes))
        return Layout(self.boxes, canvas, (0, 0), None, None)


@dataclass(frozen=True)
class MeasuredGrid:
    """Half-open content intervals in original, EXIF-oriented pixels."""
    source_size: tuple[int, int]
    xs: tuple[tuple[int, int], ...]
    ys: tuple[tuple[int, int], ...]

    @property
    def dimensions(self):
        return len(self.ys), len(self.xs)

    @property
    def edges(self):
        w, h = self.source_size
        return self.xs[0][0], self.ys[0][0], w-self.xs[-1][1], h-self.ys[-1][1]

    @staticmethod
    def gaps(spans):
        return tuple(b[0]-a[1] for a, b in zip(spans, spans[1:]))

    def description(self):
        def fmt(values):
            return '/'.join(map(str, values))
        return (f'외곽(좌/상/우/하) {fmt(self.edges)}px · '
                f'세로선 {fmt(self.gaps(self.xs))}px · 가로선 {fmt(self.gaps(self.ys))}px')

    def layout(self, size, rows, cols):
        if size != self.source_size or (rows, cols) != self.dimensions:
            raise ValueError('원본 크기 또는 배열이 바뀌었습니다. 공통값으로 복귀 후 다시 인식하세요.')
        boxes = tuple((x, y, right, bottom)
                      for y, bottom in self.ys for x, right in self.xs)
        cell = tuple(spans[0][1]-spans[0][0] for spans in (self.xs, self.ys))
        return Layout(boxes, cell, (0, 0), rows, cols)

    @staticmethod
    def near_equal(spans):
        sizes = [b-a for a, b in spans]
        return max(sizes) <= min(sizes)*1.04

    def uniform(self):
        if any(len({b-a for a, b in spans}) > 1 for spans in (self.xs, self.ys)):
            return None
        outer = self.xs[0][0]
        gap = self.gaps(self.xs)[0]
        if len(set(self.edges)) == 1 and len(set(self.gaps(self.xs)+self.gaps(self.ys))) == 1:
            return outer, gap
        return None


class InputChanged(ValueError):
    """Do not publish a staged output if its source changed during encoding."""


def source_identity(path):
    stat = path.stat()
    return path, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino


def verify_input(identity):
    try:
        if source_identity(identity[0]) == identity:
            return
    except OSError:
        pass
    raise InputChanged('저장 중 원본이 변경되거나 사라졌습니다. 원본을 다시 확인하세요.')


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
    seq = list(range(len(layout.boxes)))
    if column_first:
        seq.sort(key=lambda i: layout.boxes[i][:2])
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


def make_frame(image, box, size, background='white', *, canvas=None):
    tile = image.crop(box)
    target = size
    if canvas:
        # Scale every rectangle by the same factor as the full canvas.
        scale = max(size) / max(canvas)
        target = tuple(min(bound, max(1, round(side * scale)))
                       for side, bound in zip(tile.size, size))
    if tile.size != target:
        tile = tile.resize(target, Image.Resampling.LANCZOS)
    bg = Image.new('RGBA', size, background)
    bg.alpha_composite(tile, ((size[0]-tile.width)//2, (size[1]-tile.height)//2))
    return bg.convert('RGB')


class OutputLimitError(ValueError):
    """GIF dimensions or pixel budget exceeded."""


def validate_output(layout, order, duration, max_side):
    if not order or any(not 0 <= i < len(layout.boxes) for i in order):
        raise ValueError('유효한 프레임이 없습니다.')
    if not 20 <= duration <= 10000 or duration % 10:
        raise ValueError('프레임 시간은 20~10000ms, 10ms 단위여야 합니다.')
    return validate_canvas(layout.size, len(order), max_side)


def validate_canvas(source_size, count, max_side):
    size = output_size(source_size, max_side)
    if max(size) > 65535 or size[0] * size[1] * count > 160_000_000:
        raise OutputLimitError('프레임이 너무 큽니다. 최대 출력 크기를 줄여 주세요.')
    return size


def single_destination(source, selected):
    target = Path(selected)
    if target.suffix.lower() != '.gif':
        target = Path(str(target) + '.gif')
    if target.resolve() == source.resolve() or (target.exists() and target.samefile(source)):
        raise ValueError('원본과 다른 파일을 선택하세요.')
    return target


@contextmanager
def staged_output(folder):
    with tempfile.NamedTemporaryFile(dir=folder, prefix='.gridgif-', suffix='.tmp',
                                     delete=False) as stream:
        temp = Path(stream.name)
    try:
        yield temp
    finally:
        temp.unlink(missing_ok=True)


def publish_new(temp, target):
    # POSIX rename replaces existing files. A hard link fails atomically on collision.
    if os.name == 'nt':
        os.rename(temp, target)
    else:
        os.link(temp, target)


def timed_frames(images, count, duration, progress):
    previous = None
    elapsed = 0
    for n, image in enumerate(images, 1):
        frame = image.quantize(
            colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.FLOYDSTEINBERG)
        # GIF stores a 16-bit delay in hundredths of a second.
        if previous is not None and (elapsed + duration > 655350 or frame != previous):
            yield previous, elapsed
            elapsed = 0
        previous = frame
        elapsed += duration
        if progress:
            progress(n, count)
    yield previous, elapsed


def write_gif(image, layout, order, temp, duration, max_side, infinite, background, progress):
    size = validate_output(layout, order, duration, max_side)
    images = (make_frame(image, layout.boxes[i], size, background,
                         canvas=layout.size if layout.irregular else None) for i in order)
    encode_gif(temp, timed_frames(images, len(order), duration, progress), infinite)
    return size


def encode_gif(temp, frames, infinite):
    # Write individual full frames so Pillow cannot recombine split delays.
    with temp.open('wb') as stream:
        for index, (frame, delay) in enumerate(frames):
            if index == 0:
                info = {'duration': delay}
                if infinite:
                    info['loop'] = 0
                header, _ = GifImagePlugin.getheader(frame, info=info)
                stream.writelines(header)
            stream.writelines(GifImagePlugin.getdata(
                frame, duration=delay, disposal=2, include_color_table=index > 0))
        stream.write(b';')


def save_gif(image, layout, order, path, duration=200, max_side=0,
             infinite=True, background='white', progress=None, *, overwrite=True, expected=None):
    target = Path(path)
    with staged_output(target.parent) as temp:
        size = write_gif(image, layout, order, temp, duration, max_side, infinite, background, progress)
        if expected is not None:
            verify_input(expected)
        if overwrite:
            os.replace(temp, target)
        else:
            publish_new(temp, target)
    return size
