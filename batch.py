"""Batch conversion without Tk dependencies."""
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from decisions import pixel_digest
from guides import Confidence, assess_auto_collage, assess_grid, assess_unified

from gif_grid import (Collage, InputChanged, MeasuredGrid, OutputLimitError, frame_order, grid_layout,
                      load_image, publish_new, source_identity, staged_output, validate_output,
                      verify_input, write_gif)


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
    measured: MeasuredGrid | Collage | None = None
    output: str = 'gif'
    photo_format: str = 'PNG'
    quality: int = 95

    def __post_init__(self):
        if self.output not in ('gif', 'photos', 'both') or self.photo_format not in ('PNG', 'JPG'):
            raise ValueError('저장 방식과 사진 형식을 확인하세요.')
        if type(self.quality) is not int or not 1 <= self.quality <= 100:
            raise ValueError('JPG 품질은 1~100 사이여야 합니다.')

    def plan(self, image):
        if self.measured:
            layout = self.measured.layout(image.size, self.rows, self.cols)
        else:
            layout = grid_layout(*image.size, self.rows, self.cols, self.outer, self.gutter)
        include_gif = self.output != 'photos'
        order = frame_order(layout, self.column_first, self.reverse, self.limit,
                            include_gif and self.pingpong)
        if include_gif:
            validate_output(layout, order, self.duration, self.max_side)
        return layout, order


def publish_batch(temp, folder, stem, next_numbers=None):
    """Claim a unique name even when two instances export to the same folder."""
    key = folder, Path(stem), 'gif'
    number = next_numbers.get(key, 1) if next_numbers is not None else 1
    while True:
        suffix = '' if number == 1 else f'_{number}'
        target = folder / f'{stem}_animated{suffix}.gif'
        try:
            publish_new(temp, target)
            if next_numbers is not None:
                next_numbers[key] = number + 1
            return target
        except FileExistsError:
            number += 1


@dataclass(frozen=True)
class Job:
    id: str
    path: Path
    settings: Settings
    folder: Path
    automatic: bool = False
    collage: bool | None = False  # None selects unified detection
    review_digest: bytes | None = None


@dataclass(frozen=True)
class Update:
    job: Job
    state: str
    frame: int = 0
    total: int = 0
    result: Path | None = None
    error: str = ''
    cause: str = ''
    photo_paths: tuple[Path, ...] = ()


def targets(items, mode):
    """Recovery follows the original jobs even if checkboxes have changed."""
    if mode == 'all':
        return list(items)
    if mode == 'reviewed':
        return [i for i in items if i.checked and i.state == '대기' and i.review_digest is not None]
    if mode == 'new':
        return [i for i in items if i.checked and
                (i.state == '대기' or (i.state == '실패' and i.job is None))]
    state = {'resume': '미처리', 'retry': '실패'}[mode]
    return [i for i in items if i.state == state and i.job is not None]


def snapshot(items, settings=None, folder=None, *, automatic=False, collage=False):
    if settings is None:
        return recovery_jobs(items, folder=folder)
    return tuple(Job(item.id, item.path, settings if automatic else item.effective(settings),
                     Path(folder) if folder is not None else item.job.folder, automatic, collage,
                     None if automatic else item.review_digest)
                 for item in items)


def recovery_jobs(items, settings=None, folder=None):
    """Retain each job's mode, even when retrying with current output options."""
    jobs = []
    for item in items:
        job = item.job
        if settings is not None:
            job = replace(job, settings=settings if job.automatic else item.effective(settings),
                          review_digest=None if job.automatic else item.review_digest)
        if folder is not None:
            job = replace(job, folder=Path(folder))
        jobs.append(job)
    return tuple(jobs)


def apply_update(item, update):
    item.photo_paths = update.photo_paths
    item.job = update.job
    item.state = update.state
    item.error = update.error
    if update.state == '완료':
        item.result = update.result
        if update.job.automatic:
            settings = update.job.settings
            label = (f'콜라주 {len(settings.measured.boxes)}개 영역' if isinstance(settings.measured, Collage)
                     else f'{settings.rows}행 × {settings.cols}열')
            output = f'사진 {len(update.photo_paths)}장' if update.photo_paths else update.result.name
            item.auto_note = f'자동 저장 완료 · {label} · {output}'
        else:
            item.preview_error = ''
    elif update.state in ('확인 필요', '보류'):
        item.auto_note = review_note(update)


def review_note(update):
    action = '이 파일만 조정 → 콜라주 인식 또는 영역 편집' if update.job.collage else '이 파일만 조정'
    if not update.job.automatic:
        return f'{update.state} · {update.cause}\n{action}에서 경계를 다시 적용하세요.'
    return (f'{update.state} · {update.cause}\n수동 설정 → 이 파일 저장 '
            f'또는 {action}을 선택하세요.')


def explain_failure(stage, exc):
    if isinstance(exc, (MemoryError, OutputLimitError, Image.DecompressionBombError)):
        hint = '메모리 제한 · 원본 해상도나 최대 변을 줄여 주세요.'
    else:
        hint = {
            'read': '읽기 실패 · 원본 파일과 접근 권한을 확인하세요.',
            'grid': '격자 불일치 · 행과 열, 외곽 및 간격을 확인하세요.',
            'write': '쓰기 실패 · 저장 폴더와 쓰기 권한, 여유 공간을 확인하세요.',
        }[stage]
    return f'{hint}\n{type(exc).__name__} {exc}'.rstrip()


def _publish_folder(staged, parent, stem):
    """Reserve a new folder and roll back only files published by this job."""
    number = 1
    while True:
        suffix = '' if number == 1 else f'_{number}'
        folder = parent / f'{stem}_photos{suffix}'
        try:
            folder.mkdir()
            break
        except FileExistsError:
            number += 1
    published = []
    try:
        for path in sorted(staged.iterdir()):
            target = folder / path.name
            publish_new(path, target)
            published.append(target)
    except BaseException:
        for target in published:
            target.unlink(missing_ok=True)
        folder.rmdir()
        raise
    return folder


def _publish_photos(staged, parent, stem, names, next_numbers=None):
    """Claim a common prefix for the whole set without replacing existing files."""
    key = parent, Path(stem), Path(names[0]).suffix
    number = next_numbers.get(key, 1) if next_numbers is not None else 1
    while True:
        prefix = stem if number == 1 else f'{stem}_{number}'
        targets = tuple(parent / (prefix + name[len(stem):]) for name in names)
        number += 1
        if any(path.exists() for path in targets):
            continue
        published = []
        try:
            for name, target in zip(names, targets):
                source = staged / name
                publish_new(source, target)
                published.append((source, target))
            if next_numbers is not None:
                next_numbers[key] = number
            return targets
        except BaseException as exc:
            # Windows publish moves the source. Restore it before retrying
            # a collision with another writer. POSIX keeps a staging link.
            for source, target in published:
                if source.exists():
                    target.unlink(missing_ok=True)
                else:
                    target.rename(source)
            if not isinstance(exc, FileExistsError):
                raise


def _save_photo(image, box, target, settings):
    with image.crop(box) as tile:
        # The source EXIF and embedded thumbnail belong to the entire sheet.
        tile.info.clear()
        if settings.photo_format == 'PNG':
            tile.save(target, format='PNG')
        else:
            with Image.new('RGB', tile.size, settings.background) as rgb:
                rgb.paste(tile, mask=tile.getchannel('A'))
                rgb.save(target, format='JPEG', quality=settings.quality, subsampling=0)


def _export(job, image, layout, order, notify, identity, next_numbers):
    settings = job.settings
    stem = job.path.stem
    photos = list(dict.fromkeys(order)) if settings.output != 'gif' else []
    total = len(photos) + (len(order) if settings.output != 'photos' else 0)

    def progress(n):
        notify(Update(job, '처리 중', n, total))

    def encode(target):
        write_gif(image, layout, order, target, settings.duration, settings.max_side,
                  settings.infinite, settings.background, lambda n, _: progress(len(photos)+n))

    if settings.output == 'gif':
        with staged_output(job.folder) as temp:
            encode(temp)
            verify_input(identity)
            return publish_batch(temp, job.folder, stem, next_numbers), ()

    with TemporaryDirectory(dir=job.folder, prefix='.gridgif-') as temp:
        staged = Path(temp)
        names = []
        for n, index in enumerate(photos, 1):
            path = staged / f'{stem}_{n:03d}.{settings.photo_format.lower()}'
            _save_photo(image, layout.boxes[index], path, settings)
            names.append(path.name)
            progress(n)
        if settings.output == 'photos':
            verify_input(identity)
            return job.folder, _publish_photos(staged, job.folder, stem, names, next_numbers)
        encode(staged / f'{stem}_animated.gif')
        verify_input(identity)
        folder = _publish_folder(staged, job.folder, stem)
        return folder, tuple(folder / name for name in names)


def changed_review(job, image, digest=None):
    if job.review_digest is not None and (digest or pixel_digest(image)) != job.review_digest:
        if job.automatic:
            return Update(job, '확인 필요', cause='미리보기 후 원본이 변경됐습니다. 경계를 다시 확인하세요.')
        return Update(replace(job, collage=isinstance(job.settings.measured, Collage)),
                      '확인 필요', cause='검토 후 원본이 변경됐습니다. 경계를 다시 확인하세요.')
    return None


def analyze(image, collage):
    detect = {None: assess_unified, True: assess_auto_collage, False: assess_grid}
    return detect[collage](image)


def detected_settings(settings, grid):
    """Shared geometry for preview and export. An excessive limit blocks export."""
    if isinstance(grid, Collage):
        count = len(grid.boxes)
        label = f'콜라주 {count}장'
        settings = replace(settings, measured=grid)
    else:
        rows, cols = grid.dimensions
        count = rows * cols
        label = f'{rows}행 × {cols}열'
        settings = replace(settings, rows=rows, cols=cols, outer=0, gutter=0, measured=grid)
    if settings.limit > count:
        return replace(settings, limit=0), f'{label}입니다. 프레임 수를 {count} 이하로 줄이세요.'
    return settings, ''


def process(job, notify, *, decisions=None, next_numbers=None):
    settings = job.settings
    stage = 'read'
    try:
        identity = source_identity(job.path)
        with load_image(job.path) as image:
            digest = pixel_digest(image) if job.review_digest else None
            changed = changed_review(job, image, digest)
            if changed:
                return changed
            stage = 'grid'
            if job.automatic:
                # Reuse geometry only for the pixels just decoded for export.
                hit = decisions.lookup(identity, job.collage, image, digest) if decisions else None
                assessment = hit[0] if hit else analyze(image, job.collage)
                if assessment.confidence is not Confidence.HIGH or assessment.grid is None:
                    return Update(job, assessment.confidence.value, cause=assessment.reason)
                settings, warning = detected_settings(settings, assessment.grid)
                if warning:
                    return Update(job, '확인 필요', cause=warning)
                job = replace(job, settings=settings)
            layout, order = settings.plan(image)
            stage = 'write'
            target, paths = _export(job, image, layout, order, notify, identity, next_numbers)
    except InputChanged as exc:
        return Update(job, '확인 필요', cause=str(exc))
    except (OSError, ValueError, MemoryError, Image.DecompressionBombError, SyntaxError) as exc:
        return Update(job, '실패', error=explain_failure(stage, exc), cause=str(exc))
    return Update(job, '완료', result=target, photo_paths=paths)


def run_jobs(jobs, notify, stop, *, decisions=None):
    # Per-run hints only. Atomic publication still resolves concurrent writers.
    next_numbers = {}
    for job in jobs:
        if stop.is_set():
            notify(Update(job, '미처리'))
            continue
        notify(Update(job, '처리 중'))
        notify(process(job, notify, decisions=decisions, next_numbers=next_numbers))


def convert(paths, folder, settings, notify, stop):
    """Keep the original index-based interface for non-GUI callers."""
    jobs = tuple(Job(str(index), path, settings, Path(folder)) for index, path in enumerate(paths))

    def forward(update):
        index = int(update.job.id)
        if update.state == '완료':
            notify(index, '완료', update.result.name)
        elif update.state == '실패':
            notify(index, '실패', update.cause)
        elif update.frame:
            notify(index, f'프레임 {update.frame}/{update.total}')
        elif update.state == '처리 중':
            notify(index, '불러오는 중')

    run_jobs(jobs, forward, stop)
