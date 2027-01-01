"""Single-file Pillow cache and a latest-request-only worker. No Tk objects."""
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Condition, Thread

from PIL import Image, ImageDraw

from batch import Settings, analyze, detected_settings
from decisions import DecisionCache, pixel_digest
from guides import Confidence
from gif_grid import Layout, source_identity, load_image, make_frame, output_size


class ReviewChanged(ValueError):
    """The approved geometry belongs to a different image."""


@dataclass(frozen=True)
class Request:
    path: Path
    settings: Settings
    source_box: tuple[int, int]
    frame_box: tuple[int, int]

    automatic: bool = False
    collage: bool | None = None
    review_digest: bytes | None = None

    def visual_key(self):
        return replace(self, settings=replace(self.settings, duration=200, infinite=True))


@dataclass
class Preview:
    original: Image.Image
    layout: Layout
    order: list[int]
    size: tuple[int, int]
    source: Image.Image
    coords: list[tuple]
    frames: list[Image.Image]
    identity: tuple
    hint: str
    warning: str
    digest: bytes | None


def fit(size, box):
    scale = min(1, *(max(1, bound - 12) / side for side, bound in zip(size, box)))
    return tuple(max(1, round(side * scale)) for side in size)


def source_overlay(image, layout, size, included=None):
    base = Image.new('RGBA', size, '#384354')
    base.alpha_composite(image.resize(size, Image.Resampling.LANCZOS))
    overlay = Image.new('RGBA', size, (215, 45, 50, 105))
    draw = ImageDraw.Draw(overlay)
    sx, sy = size[0] / image.width, size[1] / image.height
    coords = []
    for a, b, c, d in layout.boxes:
        x, y = round(a * sx), round(b * sy)
        rect = (x, y, max(x, round(c * sx) - 1), max(y, round(d * sy) - 1))
        if included is None or len(coords) in included:
            draw.rectangle(rect, fill=(0, 0, 0, 0), outline=(255, 255, 255, 230))
        coords.append(rect)
    return Image.alpha_composite(base, overlay), coords


class PreviewCache:
    def __init__(self, decisions=None):
        self.decisions = decisions or DecisionCache()
        self.file_key = self.source_key = self.frame_key = None
        self.frames = {}

    def compute(self, request):
        path, settings = request.path, request.settings
        identity = source_identity(path)
        if identity != self.file_key:
            self.original = load_image(path)
            self.assessments = {}
            self.digest = None
            self.file_key = identity
            self.source_key = self.frame_key = None
            self.frames.clear()
        hint = warning = ''
        digest = None
        if request.review_digest is not None:
            if self.digest is None:
                self.digest = pixel_digest(self.original)
            if self.digest != request.review_digest:
                raise ReviewChanged('검토 후 원본이 변경됐습니다. 이 파일만 조정에서 다시 확인하세요.')
            if request.automatic:
                hint = '검토 완료 미리보기 · 자동 저장 시 재인식'
                digest = self.digest
        elif request.automatic:
            if request.collage not in self.assessments:
                hit = self.decisions.lookup(identity, request.collage, self.original, self.digest)
                if hit:
                    self.assessments[request.collage], self.digest = hit
                else:
                    self.assessments[request.collage] = analyze(self.original, request.collage)
            result = self.assessments[request.collage]
            if result.grid is None:
                hint = result.confidence.value + ' · 수동 예시'
                warning = f'{hint} · {result.reason} 사선·겹침은 이 파일만 조정 → 영역 편집에서 직접 지정하세요.'
                try:
                    settings.plan(self.original)
                except ValueError:
                    settings = replace(settings, measured=None, rows=1, cols=1, outer=0, gutter=0, limit=0)
                    hint = result.confidence.value + ' · 원본'
                    warning = f'{hint} · {result.reason} 사선·겹침은 이 파일만 조정 → 영역 편집에서 직접 지정하세요.'
            else:
                settings, warning = detected_settings(settings, result.grid)
                if result.confidence is not Confidence.HIGH:
                    hint = result.confidence.value + ' · 후보'
                    warning = f'{hint} · {result.reason}'
                elif warning:
                    hint = '확인 필요 · 전체 후보'
                else:
                    hint = '자동 인식 · 빨간색 제외'
                    if self.digest is None:
                        self.digest = pixel_digest(self.original)
                    digest = self.digest
                    self.decisions.remember(identity, request.collage, digest, result)
        layout, order = settings.plan(self.original)
        size = layout.size if settings.output == 'photos' else output_size(layout.size, settings.max_side)
        source_size = fit(self.original.size, request.source_box)
        included = frozenset(order)
        if self.source_key != (layout, source_size, included):
            self.source, self.coords = source_overlay(self.original, layout, source_size, included)
            self.source_key = (layout, source_size, included)
        # A reversed or longer order may eventually populate every tile.
        bound = min(420, int((12_000_000 / len(layout.boxes)) ** .5))
        frame_size = fit(output_size(size, bound), request.frame_box)
        key = (layout, frame_size, settings.background)
        if self.frame_key != key:
            self.frames.clear()
            self.frame_key = key
        for i in order:
            if i not in self.frames:
                self.frames[i] = make_frame(self.original, layout.boxes[i], frame_size,
                                            settings.background, canvas=layout.size if layout.irregular else None)
        return Preview(self.original, layout, order, size, self.source, self.coords,
                       [self.frames[i] for i in order], identity, hint, warning, digest)


class PreviewWorker:
    """One active computation, one pending request and at most one unread result."""
    def __init__(self):
        self.condition = Condition()
        self.generation = 0
        self.pending = self.result = None
        self.decisions = DecisionCache()
        self.cache = PreviewCache(self.decisions)
        self.closed = False
        self.thread = Thread(target=self._run, name='preview', daemon=True)
        self.thread.start()

    def invalidate(self, *, clear=False):
        with self.condition:
            self.generation += 1
            self.pending = self.result = None
            if clear:
                # Detach the cache even if the worker is still using it.
                self.cache = PreviewCache(self.decisions)

    def submit(self, request):
        with self.condition:
            if self.closed:
                return
            self.invalidate()
            self.pending = request
            self.condition.notify()

    def take(self):
        with self.condition:
            result, self.result = self.result, None
            return result

    def close(self):
        with self.condition:
            self.closed = True
            self.invalidate(clear=True)
            self.condition.notify()

    def _run(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.closed or self.pending is not None)
                if self.closed:
                    return
                generation, request, cache = self.generation, self.pending, self.cache
                self.pending = None
            try:
                result = (cache.compute(request), None)
            except ReviewChanged as exc:
                result = (None, ReviewChanged(str(exc)))
            except Exception as exc:
                result = (None, str(exc) or type(exc).__name__)
            with self.condition:
                if generation == self.generation:
                    self.result = result
            del cache, result
