"""Batch conversion without Tk dependencies."""
from dataclasses import dataclass
from pathlib import Path

from gif_grid import load_image, grid_layout, frame_order, save_gif


@dataclass(frozen=True)
class Settings:
    rows: int
    cols: int
    outer: int
    gutter: int
    duration: int
    limit: int
    max_side: int
    column_first: bool
    reverse: bool
    pingpong: bool
    infinite: bool
    background: str

    def plan(self, image):
        layout = grid_layout(*image.size, self.rows, self.cols, self.outer, self.gutter)
        order = frame_order(layout, self.column_first, self.reverse, self.limit, self.pingpong)
        return layout, order


def reserve(folder, stem):
    """Claim a unique name even when two instances export to the same folder."""
    number = 1
    while True:
        suffix = '' if number == 1 else f'_{number}'
        target = folder / f'{stem}_animated{suffix}.gif'
        try:
            target.touch(exist_ok=False)
            return target
        except FileExistsError:
            number += 1


def convert(paths, folder, settings, notify, stop):
    for index, path in enumerate(paths):
        if stop.is_set():
            break
        notify(index, '불러오는 중')
        try:
            with load_image(path) as image:
                layout, order = settings.plan(image)
                target = reserve(Path(folder), path.stem)
                try:
                    save_gif(image, layout, order, target, settings.duration,
                             settings.max_side, settings.infinite, settings.background,
                             lambda n, total: notify(index, f'프레임 {n}/{total}'))
                except Exception:
                    target.unlink(missing_ok=True)
                    raise
        except Exception as exc:
            notify(index, '실패', str(exc))
        else:
            notify(index, '완료', target.name)
