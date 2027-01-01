"""Turn ordered still photos into one GIF without retaining full-size frames."""
from dataclasses import dataclass
from pathlib import Path
import os

from PIL import Image
from gif_grid import (encode_gif, load_image, publish_new,
                      single_destination, staged_output, timed_frames, validate_canvas)


class SourceChanged(ValueError):
    """The preview no longer represents the files on disk."""


def source_stamp(path):
    try:
        stat = path.stat()
    except OSError as exc:
        raise SourceChanged(f'{path.name} · 파일을 복원하거나 목록에서 제외한 후 다시 확인하세요.') from exc
    return path, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino


def verify_sources(stamps):
    for stamp in dict.fromkeys(stamps):
        path = stamp[0]
        if source_stamp(path) != stamp:
            raise SourceChanged(f'{path.name} · 원본이 변경됐습니다. 새 미리보기를 확인한 후 다시 저장하세요.')


@dataclass(frozen=True)
class Sequence:
    paths: tuple[Path, ...]
    duration: int = 200
    max_side: int = 1080
    background: str = 'white'
    infinite: bool = True
    fixed_size: tuple[int, int] | None = None

    def __post_init__(self):
        if not 20 <= self.duration <= 10000 or self.duration % 10:
            raise ValueError('사진 시간은 20~10000ms, 10ms 단위로 입력하세요.')
        if not 0 <= self.max_side <= 8192:
            raise ValueError('최대 변은 0~8192px로 입력하세요.')

    def size(self, first_size=None):
        if self.fixed_size is not None:
            if min(self.fixed_size) < 1:
                raise ValueError('고정 크기는 양수여야 합니다.')
            return validate_canvas(self.fixed_size, len(self.paths), 0)
        if first_size is not None:
            return validate_canvas(first_size, len(self.paths), self.max_side)
        with load_image(self.paths[0]) as first:
            return validate_canvas(first.size, len(self.paths), self.max_side)

    def frame(self, path, size):
        with load_image(path) as source:
            return self.render(source, size)

    def render(self, source, size):
        scale = min(size[0]/source.width, size[1]/source.height)
        fitted = (max(1, round(source.width*scale)), max(1, round(source.height*scale)))
        tile = source.resize(fitted, Image.Resampling.LANCZOS)
        canvas = Image.new('RGB', size, self.background)
        canvas.paste(tile, ((size[0]-tile.width)//2, (size[1]-tile.height)//2), tile)
        return canvas

    def save(self, path, overwrite=False, progress=None, *, expected=None):
        if len(self.paths) < 2:
            raise ValueError('사진을 두 장 이상 추가하세요.')
        if expected is not None:
            if tuple(stamp[0] for stamp in expected) != self.paths:
                raise SourceChanged('사진 목록이 변경됐습니다. 미리보기를 다시 확인하세요.')
            verify_sources(expected)
        for source in self.paths:
            path = single_destination(source, path)
        size = self.size()
        images = (self.frame(source, size) for source in self.paths)
        with staged_output(path.parent) as temp:
            encode_gif(temp, timed_frames(images, len(self.paths), self.duration, progress), self.infinite)
            if expected is not None:
                verify_sources(expected)
            if overwrite:
                os.replace(temp, path)
            else:
                publish_new(temp, path)
        return path
