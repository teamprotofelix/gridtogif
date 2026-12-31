"""Resize whole still images without cropping or replacing files."""
from dataclasses import dataclass
from pathlib import Path
import re

from PIL import Image

from gif_grid import load_image, publish_new, staged_output
from worklist import folder_images


def folder_sources(folder):
    # Explicit file selection still accepts these names.
    return [p for p in folder_images(folder)
            if not re.search(r'_thumbnail(?:_\d+)?$', p.stem, re.IGNORECASE)]


@dataclass(frozen=True)
class Thumbnail:
    limit: int = 320
    format: str = 'PNG'

    def __post_init__(self):
        if not 1 <= self.limit <= 4096:
            raise ValueError('긴 변은 1~4096px로 입력하세요.')
        if self.format not in ('PNG', 'JPG'):
            raise ValueError('PNG 또는 JPG를 선택하세요.')

    def render(self, source, *, preview=False):
        with load_image(source) as image:
            original = image.size
            image.thumbnail((self.limit, self.limit), Image.Resampling.LANCZOS)
            size = image.size
            if preview:
                image.thumbnail((300, 240), Image.Resampling.LANCZOS)
            if self.format == 'JPG':
                result = Image.new('RGB', image.size, 'white')
                result.paste(image, mask=image.getchannel('A'))
            else:
                result = image.copy()
                result.info.clear()
        return result, original, size

    def save(self, source, folder):
        tile, _, size = self.render(source)
        with tile, staged_output(folder) as temp:
            if self.format == 'JPG':
                tile.save(temp, format='JPEG', quality=90)
            else:
                tile.save(temp, format='PNG')
            number = 1
            while True:
                suffix = '' if number == 1 else f'_{number}'
                dest = Path(folder) / f'{source.stem}_thumbnail{suffix}.{self.format.lower()}'
                try:
                    publish_new(temp, dest)
                    return dest, size
                except FileExistsError:
                    number += 1


def export_thumbnails(settings, paths, folder, stop, events):
    for i, source in enumerate(paths):
        if stop.is_set():
            break
        try:
            dest, size = settings.save(source, folder)
        except Exception as exc:
            events.put((i, None, str(exc) or type(exc).__name__))
        else:
            events.put((i, dest, '%d×%d' % size))
