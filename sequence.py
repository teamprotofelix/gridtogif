"""Turn ordered still photos into one GIF without retaining full-size frames."""
from dataclasses import dataclass
from pathlib import Path
import os

from PIL import Image
from gif_grid import (encode_gif, load_image, publish_new,
                      single_destination, staged_output, timed_frames, validate_canvas)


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

    def size(self):
        if self.fixed_size is not None:
            if min(self.fixed_size) < 1:
                raise ValueError('고정 크기는 양수여야 합니다.')
            return validate_canvas(self.fixed_size, len(self.paths), 0)
        with load_image(self.paths[0]) as first:
            return validate_canvas(first.size, len(self.paths), self.max_side)

    def frame(self, path, size):
        with load_image(path) as source:
            scale = min(size[0]/source.width, size[1]/source.height)
            fitted = (max(1, round(source.width*scale)), max(1, round(source.height*scale)))
            tile = source.resize(fitted, Image.Resampling.LANCZOS)
            canvas = Image.new('RGB', size, self.background)
            canvas.paste(tile, ((size[0]-tile.width)//2, (size[1]-tile.height)//2), tile)
            return canvas

    def save(self, path, overwrite=False, progress=None):
        if len(self.paths) < 2:
            raise ValueError('사진을 두 장 이상 추가하세요.')
        for source in self.paths:
            path = single_destination(source, path)
        size = self.size()
        images = (self.frame(source, size) for source in self.paths)
        with staged_output(path.parent) as temp:
            encode_gif(temp, timed_frames(images, len(self.paths), self.duration, progress), self.infinite)
            if overwrite:
                os.replace(temp, path)
            else:
                publish_new(temp, path)
        return path
