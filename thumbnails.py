"""Resize whole still images without cropping or replacing files."""
from dataclasses import dataclass
from pathlib import Path
import re

from PIL import Image, UnidentifiedImageError

from gif_grid import source_identity, verify_input, load_image, publish_new, staged_output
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

    def save(self, source, folder, *, next_numbers=None):
        identity = source_identity(source)
        tile, _, size = self.render(source)
        with tile, staged_output(folder) as temp:
            if self.format == 'JPG':
                tile.save(temp, format='JPEG', quality=90)
            else:
                tile.save(temp, format='PNG')
            verify_input(identity)
            # A hint only. publish_new still arbitrates every collision, even
            # if another process creates a file between two saves.
            key = Path(source.stem)
            number = next_numbers.get(key, 1) if next_numbers is not None else 1
            while True:
                suffix = '' if number == 1 else f'_{number}'
                dest = Path(folder) / f'{source.stem}_thumbnail{suffix}.{self.format.lower()}'
                try:
                    publish_new(temp, dest)
                    if next_numbers is not None:
                        next_numbers[key] = number + 1
                    return dest, size
                except FileExistsError:
                    number += 1


def export_thumbnails(settings, paths, folder, stop, events):
    next_numbers = {}
    for i, source in enumerate(paths):
        if stop.is_set():
            break
        try:
            dest, size = settings.save(source, folder, next_numbers=next_numbers)
        except Exception as exc:
            if isinstance(exc, UnidentifiedImageError):
                reason = '이미지 형식이나 파일 손상을 확인하세요.'
            elif isinstance(exc, PermissionError):
                reason = '원본 읽기 및 저장 폴더 쓰기 권한을 확인하세요.'
            elif isinstance(exc, FileNotFoundError):
                reason = '원본 또는 저장 폴더를 찾을 수 없습니다.'
            else:
                reason = '썸네일을 만들 수 없습니다.'
            events.put((i, None, f'{reason} {str(exc) or type(exc).__name__}'))
        else:
            events.put((i, dest, '%d×%d' % size))


@dataclass(frozen=True)
class Result:
    state: str
    folder: Path
    output: Path | None = None
    note: str = ''
