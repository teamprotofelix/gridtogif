"""Ordered export items independent of Tk."""
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from uuid import uuid4

from batch import Job
from gif_grid import Collage, MeasuredGrid


def file_stamp(path):
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino


def folder_images(folder):
    extensions = {'.jpg', '.jpeg', '.png', '.webp', '.bmp'}
    return sorted((p for p in Path(folder).iterdir()
                   if p.suffix.lower() in extensions and p.is_file()),
                  key=lambda p: p.name.casefold())


@dataclass(frozen=True)
class GridOverride:
    outer: int
    gutter: int
    rows: int | None = None
    cols: int | None = None
    measured: MeasuredGrid | Collage | None = None

    def __post_init__(self):
        if isinstance(self.measured, Collage) and (self.rows, self.cols) != (None, None):
            raise ValueError('콜라주에 행·열을 지정할 수 없습니다.')
        if isinstance(self.measured, MeasuredGrid) and self.measured.dimensions != (self.rows, self.cols):
            raise ValueError('측정한 배열과 행·열이 다릅니다.')
        if (self.rows, self.cols) != (None, None) and not all(
                type(v) is int and 1 <= v <= 12 for v in (self.rows, self.cols)):
            raise ValueError('행과 열은 각각 1~12 사이여야 합니다.')
        if not all(type(v) is int and 0 <= v <= 2000 for v in (self.outer, self.gutter)):
            raise ValueError('외곽과 간격은 각각 0~2000px 사이여야 합니다.')


@dataclass
class Item:
    path: Path
    id: str = field(default_factory=lambda: uuid4().hex, init=False)
    checked: bool = True
    state: str = '대기'
    job: Job | None = None
    result: Path | None = None
    photo_paths: tuple[Path, ...] = ()
    error: str = ''
    preview_error: str = ''
    auto_note: str = ''
    size: str = '—'
    override: GridOverride | None = None
    review_digest: bytes | None = None
    stamp: tuple | None = None

    def effective(self, common):
        if self.override is None:
            return common
        return replace(common, rows=self.override.rows or common.rows,
                       cols=self.override.cols or common.cols,
                       measured=self.override.measured,
                       outer=self.override.outer, gutter=self.override.gutter)


class WorkList:
    def __init__(self):
        self.items: dict[str, Item] = {}

    @property
    def checked(self):
        return [item for item in self.items.values() if item.checked]

    @property
    def pending_reviews(self):
        return [item.id for item in self.items.values() if item.state in ('확인 필요', '보류')]

    def next_review(self, current):
        """Cycle through pending batch rows without changing the export selection."""
        keys = list(self.items)
        start = keys.index(current)+1 if current in self.items else 0
        pending = set(self.pending_reviews)
        return next((key for key in keys[start:]+keys[:start] if key in pending), None)

    def add(self, paths):
        known = {item.path for item in self.items.values()}
        added = duplicates = 0
        resolved = [Path(path).resolve() for path in paths]
        for path in resolved:
            if path in known:
                duplicates += 1
                continue
            item = Item(path, stamp=file_stamp(path))
            self.items[item.id] = item
            known.add(path)
            added += 1
        return added, duplicates

    def labels(self):
        # Rebuild once when the list changes, not on every frame or state update.
        counts = Counter(i.path.name.casefold() for i in self.items.values())
        return {i.id: (f'{i.path.parent.name} / {i.path.name}'
                       if counts[i.path.name.casefold()] > 1 else i.path.name)
                for i in self.items.values()}

    def label(self, item):
        return self.labels()[item.id]
