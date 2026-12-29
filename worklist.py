"""Ordered, session-only export items independent of Tk."""
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from batch import Job


def folder_images(folder):
    extensions = {'.jpg', '.jpeg', '.png', '.webp', '.bmp'}
    return sorted((p for p in Path(folder).iterdir()
                   if p.suffix.lower() in extensions and p.is_file()),
                  key=lambda p: p.name.casefold())


@dataclass
class Item:
    path: Path
    id: str = field(default_factory=lambda: uuid4().hex, init=False)
    checked: bool = True
    state: str = '대기'
    job: Job | None = None
    result: Path | None = None
    error: str = ''
    preview_error: str = ''
    size: str = '—'


class WorkList:
    def __init__(self):
        self.items: dict[str, Item] = {}

    @property
    def checked(self):
        return [item for item in self.items.values() if item.checked]

    def add(self, paths):
        known = {item.path for item in self.items.values()}
        added = duplicates = 0
        resolved = [Path(path).resolve() for path in paths]
        for path in resolved:
            if path in known:
                duplicates += 1
                continue
            item = Item(path)
            self.items[item.id] = item
            known.add(path)
            added += 1
        return added, duplicates

    def label(self, item):
        path = item.path
        if any(other is not item and other.path.name.casefold() == path.name.casefold()
               for other in self.items.values()):
            return f'{path.parent.name} / {path.name}'
        return path.name
