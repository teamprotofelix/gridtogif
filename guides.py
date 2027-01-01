"""Pixel-accurate grid inspection, independent of Tk."""
from dataclasses import dataclass
from enum import Enum

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat

from gif_grid import Collage, MeasuredGrid


def boundary_points(layout):
    """Visit every grid intersection, including the four outer corners."""
    if layout.irregular:
        return list(dict.fromkeys((x, y) for l, t, r, b in layout.boxes
                                  for x in (l, r) for y in (t, b)))
    xs = [box[0] for box in layout.boxes[:layout.cols]] + [layout.boxes[-1][2]]
    ys = [box[1] for box in layout.boxes[::layout.cols]] + [layout.boxes[-1][3]]
    return [(x, y) for y in ys for x in xs]


def differing_edges(first, second):
    """Return only the parts of rectangle outlines present in one layout.

    Sweep endpoints separately on each line. Adjacent panels may share
    an edge, so count coverage instead of comparing whole rectangles.
    """
    lines = {}
    for side, boxes in enumerate((first, second)):
        for x, y, r, b in boxes:
            for vertical, pos, lo, hi in ((True, x, y, b), (True, r, y, b),
                                         (False, y, x, r), (False, b, x, r)):
                events = lines.setdefault((vertical, pos), {})
                events.setdefault(lo, [0, 0])[side] += 1
                events.setdefault(hi, [0, 0])[side] -= 1
    segments = []
    for (vertical, pos), events in sorted(lines.items()):
        counts = [0, 0]
        start = None
        for end, changes in sorted(events.items()):
            if start is not None and bool(counts[0]) != bool(counts[1]):
                segment = (pos, start, pos, end) if vertical else (start, pos, end, pos)
                segments.append((segment, 0 if counts[0] else 1))
            for side in range(2):
                counts[side] += changes[side]
            start = end

    def longest_first(item):
        segment, _ = item
        x, y, r, b = segment
        return -(r-x + b-y), segment

    return sorted(segments, key=longest_first)


def viewport(image, layout, box, show_mask):
    """Crop only the visible pixels. Layout right and bottom coordinates are exclusive."""
    tile = image.crop(box)
    if not show_mask:
        return tile
    overlay = Image.new('RGBA', tile.size, (245, 45, 45, 135))
    draw = ImageDraw.Draw(overlay)
    x, y, _, _ = box
    for left, top, right, bottom in layout.boxes:
        draw.rectangle((left-x, top-y, right-x-1, bottom-y-1), fill=(0, 0, 0, 0))
    return Image.alpha_composite(tile, overlay)


def _distance(a, b):
    return max(abs(x-y) for x, y in zip(a, b))


def _near_neutral(channels, trim):
    """Bound distance from black or white despite JPEG chroma bleed."""
    # Use the same trimmed extremes as the ordinary flatness check. Bound
    # every channel by the segment check's tolerance and BT.601 luma by 18.
    if channels[1][-1-trim] <= 42:
        r, g, b = (ch[-1-trim] for ch in channels[:3])
    elif channels[1][trim] >= 255-42:
        r, g, b = (255-ch[trim] for ch in channels[:3])
    else:
        return False
    return max(r, g, b) <= 42 and 299*r + 587*g + 114*b <= 18*1000


def _profile(image, horizontal, *, neutral=False):
    # Preserve every pixel along the measured axis, sampling across each line.
    w, h = image.size
    if horizontal:
        sample = image.resize((min(w, 64), h), Image.Resampling.NEAREST)
    else:
        sample = image.resize((w, min(h, 64)), Image.Resampling.NEAREST)
        sample = sample.transpose(Image.Transpose.TRANSPOSE)
    width = sample.width
    pixels = sample.tobytes()
    lines = []
    for i in range(sample.height):
        row = pixels[i*width*4:(i+1)*width*4]
        channels = [sorted(row[c::4]) for c in range(4)]
        # Ignore sparse outliers, but reject visibly textured or transparent lines.
        trim = width // 16
        opaque = channels[3][trim] >= 248
        flat = opaque and (all(ch[-1-trim]-ch[trim] <= 22 for ch in channels[:3])
                           or (neutral and _near_neutral(channels, trim)))
        lines.append((tuple(ch[width//2] for ch in channels[:3]), flat))
    return lines


def _bands(lines, count):
    """Require a narrow, distinct band at every expected internal cut."""
    period = len(lines) / count
    found = []
    i = 0
    while i < len(lines):
        color, flat = lines[i]
        start = i
        i += 1
        if not flat:
            continue
        while i < len(lines) and lines[i][1] and _distance(color, lines[i][0]) <= 20:
            i += 1
        if start == 0 or i == len(lines) or i-start > min(64, period/4):
            continue
        if min(_distance(color, lines[k][0]) for k in (start-1, i)) < 32:
            continue
        found.append((start, i, color))
    if len(found) != count-1:
        return None
    if any(abs((a+b)/2 - n*period) > period/4
           for n, (a, b, _) in enumerate(found, 1)):
        return None
    return found


def _edge(lines, color):
    for i, (pixel, flat) in enumerate(lines):
        if not flat or _distance(pixel, color) > 22:
            return i
    return 0


def suggest(image, rows, cols):
    """Return (outer, gutter) only with consistent two-axis evidence."""
    if min(rows, cols) < 2 or max(image.size) > 65535:
        return None
    if image.mode != 'RGBA':
        image = image.convert('RGBA')
    axes = []
    for horizontal, count in ((False, cols), (True, rows)):
        lines = _profile(image, horizontal)
        bands = _bands(lines, count)
        if not bands:
            return None
        axes.append((lines, bands, count))
    return _measure(axes)


def _measure(axes):
    color = axes[0][1][0][2]
    edges, widths = [], []
    for lines, bands, _ in axes:
        for a, b, pixel in bands:
            if _distance(color, pixel) > 22:
                return None
            widths.append(b-a)
        edges.extend((_edge(lines, color), _edge(reversed(lines), color)))
    if max(edges) > 64 or max(edges)-min(edges) > 1 or max(widths)-min(widths) > 1:
        return None
    outer = round(sum(edges)/4)
    gap = round(sum(widths)/len(widths))
    # Check actual cut locations, including the app's floor rounding.
    for lines, bands, count in axes:
        cell = (len(lines)-2*outer-(count-1)*gap) // count
        if cell < 8:
            return None
        for n, (a, b, _) in enumerate(bands, 1):
            end = outer+n*(cell+gap)
            if abs(end-b) > 1 or abs(end-gap-a) > 1:
                return None
    return outer, gap


def _hidden_dividers(lines, spans, color, gap):
    # Reject repeated weak lines missed by the strict flatness test.
    for parts in (2, 3):
        matches = 0
        for left, right in spans:
            for step in range(1, parts):
                middle = round(left + step/parts*(right-left+gap) - gap/2)
                start = middle - gap//2
                close = sum(_distance(pixel, color) < 42
                            for pixel, _ in lines[start:start+gap])
                if close > .86*gap:
                    matches += 1
        if matches >= .75*len(spans)*(parts-1):
            return True
    return False


def _content_intervals(lines, bands, color):
    if any(_distance(pixel, color) > 22 for _, _, pixel in bands):
        return None
    first = _edge(lines, color)
    last = _edge(reversed(lines), color)
    if max(first, last) > 64:
        return None
    starts = [first] + [b for _, b, _ in bands]
    ends = [a for a, _, _ in bands] + [len(lines)-last]
    spans = tuple(zip(starts, ends))
    sizes = [b-a for a, b in spans]
    if min(sizes) < 4 or max(sizes)-min(sizes) > 1:
        return None
    gap = min(b-a for a, b, _ in bands)
    if _hidden_dividers(lines, spans, color, gap):
        return None
    return spans


class Confidence(Enum):
    HIGH = '높음'
    REVIEW = '확인 필요'
    HOLD = '보류'


@dataclass(frozen=True)
class Assessment:
    confidence: Confidence
    reason: str
    grid: MeasuredGrid | Collage | None = None
    broken_divider: bool = False
    alternative: Collage | None = None

    @property
    def message(self):
        return f'신뢰도 {self.confidence.value} · {self.reason}'


def _samples(start, end):
    """At most 32 evenly spaced samples per cell, including both ends."""
    count = min(32, end-start)
    return [start + i*(end-start-1)//(count-1) for i in range(count)]


def _check_segments(image, grid, color, corrected=False):
    # Global profiles can hide a break in one cell. Sample the complete
    # thickness of each strip and the content immediately on both sides.
    pixels = image.load()
    warning = '바깥 경계를 1px 보정했습니다.' if corrected else ''
    for horizontal, spans, across, length in (
            (False, grid.xs, grid.ys, image.width),
            (True, grid.ys, grid.xs, image.height)):
        starts = [0] + [b for _, b in spans]
        ends = [a for a, _ in spans] + [length]
        for index, (start, end) in enumerate(zip(starts, ends)):
            if start == end:
                continue
            axis = '가로선' if horizontal else '세로선'
            label = f'{index}번째 {axis}'
            if start == 0:
                label = '위쪽 외곽' if horizontal else '왼쪽 외곽'
            elif end == length:
                label = '아래쪽 외곽' if horizontal else '오른쪽 외곽'
            for a, b in across:
                points = _samples(a, b)
                for pos in range(start, end):
                    matches = 0
                    for t in points:
                        pixel = pixels[t, pos] if horizontal else pixels[pos, t]
                        matches += pixel[3] >= 248 and _distance(pixel[:3], color) <= 42
                    if matches < .8*len(points):
                        return Assessment(Confidence.HOLD, f'{label} 일부가 끊겨 분할을 보류했습니다.',
                                          broken_divider=True)
                    if matches < .95*len(points):
                        warning = f'{label} 일부의 색이 고르지 않습니다.'
                for pos in (start-1, end):
                    if 0 <= pos < length:
                        contrast = sum(_distance((pixels[t, pos] if horizontal else pixels[pos, t])[:3],
                                                 color) >= 32 for t in points)
                        if contrast < .75*len(points):
                            warning = f'{label}과 그림의 경계가 흐립니다.'
    if warning:
        return Assessment(Confidence.REVIEW, warning, grid)
    return Assessment(Confidence.HIGH, '칸 크기가 일정하고 각 경계가 뚜렷합니다.', grid)


def assess_grid(image):
    """Classify automatic splits using geometry and local pixel evidence."""
    if max(image.size) > 65535:
        return Assessment(Confidence.HOLD, '이미지가 자동 인식 크기 제한을 초과했습니다.')
    if image.mode != 'RGBA':
        image = image.convert('RGBA')
    axes = []
    for horizontal in (False, True):
        lines = _profile(image, horizontal, neutral=True)
        candidates = []
        for count in range(2, 13):
            bands = _bands(lines, count)
            if bands:
                candidates.append((lines, bands, count))
        if len(candidates) != 1:
            axis = '행' if horizontal else '열'
            return Assessment(Confidence.HOLD, f'{axis} 수를 결정할 구분선이 불명확합니다.')
        axes.append(candidates[0])
    color = axes[0][1][0][2]
    xs, ys = (_content_intervals(lines, bands, color) for lines, bands, _ in axes)
    if not xs or not ys:
        return Assessment(Confidence.HOLD, '구분선 색이나 칸 크기가 불규칙하거나 숨은 경계가 의심됩니다.')
    if _equal_cells(xs, ys):
        return _check_segments(image, MeasuredGrid(image.size, xs, ys), color)

    # JPEG noise can shift an outside edge by one pixel. Only correct the
    # outside edges when the uniform model fits without moving any divider.
    margins = _measure(axes)
    if margins:
        outer, gap = margins
        xs = _correct_edges(xs, image.width, outer)
        ys = _correct_edges(ys, image.height, outer)
        grid = MeasuredGrid(image.size, xs, ys)
        if _equal_cells(xs, ys) and grid.uniform() == (outer, gap):
            return _check_segments(image, grid, color, corrected=True)
    return Assessment(Confidence.HOLD, '경계 보정 후에도 칸 크기가 일치하지 않습니다.')


def detect_measured(image):
    return assess_grid(image).grid


def _equal_cells(xs, ys):
    return all(len({b-a for a, b in spans}) == 1 for spans in (xs, ys))


def _correct_edges(spans, length, outer):
    return ((outer, spans[0][1]), *spans[1:-1], (spans[-1][0], length-outer))


def detect_grid(image):
    """Report only grids expressible by a single outer width and gap."""
    grid = detect_measured(image)
    margins = grid.uniform() if grid else None
    if margins:
        return (*grid.dimensions, *margins)
    return None


def _runs(projection, origin):
    """Contiguous occupied intervals, excluding outer margins."""
    spans = []
    start = None
    for pos, occupied in enumerate(projection + [0], origin):
        if occupied and start is None:
            start = pos
        elif not occupied and start is not None:
            spans.append((start, pos))
            start = None
    return spans


def _supported_box(mask, box):
    """Sparse edges often indicate a logo or a stripe inside a photograph."""
    x, y, r, b = box
    pixels = mask.load()
    xs, ys = _samples(x, r), _samples(y, b)
    for col in (x, r-1):
        if sum(bool(pixels[col, t]) for t in ys) < 3:
            return False
    for row in (y, b-1):
        if sum(bool(pixels[t, row]) for t in xs) < 3:
            return False
    return True


def _split_mask(mask):
    # Recompute projections inside each piece to find T-shaped junctions.
    # A missed small piece is more harmful than withholding the whole proposal.
    pending = [((0, 0, *mask.size), 0)]
    boxes = []
    while pending:
        box, depth = pending.pop()
        if depth > 16:
            return None
        with mask.crop(box) as region:
            xp, yp = region.getprojection()
        xs, ys = _runs(xp, box[0]), _runs(yp, box[1])
        if not xs or not ys or any(b-a < 16 for a, b in xs+ys):
            return None
        if len(boxes)+len(pending)+len(xs)*len(ys) > 144:
            return None
        for y, b in ys:
            for x, r in xs:
                if len(xs) == len(ys) == 1:
                    if not _supported_box(mask, (x, y, r, b)):
                        return None
                    boxes.append((x, y, r, b))
                else:
                    pending.append(((x, y, r, b), depth+1))
    if len(boxes) >= 2:
        return tuple(sorted(boxes, key=lambda box: (box[1], box[0])))


def assess_collage(image):
    """Propose cuts for explicit review only. Never feed the automatic saver."""
    if max(image.size) > 65535 or image.width*image.height > 40_000_000:
        return Assessment(Confidence.HOLD, '콜라주 인식 크기 제한을 초과했습니다.')
    if image.mode != 'RGBA':
        image = image.convert('RGBA')
    candidates = set()
    alpha = image.getchannel('A').point(lambda v: 255 if v > 8 else 0)
    if alpha.getextrema()[0] == 0:
        candidates.add(_split_mask(alpha))
    # JPEG chroma can bleed across a separator even when luma is stable.
    luma = image.convert('L')
    for foreground in (lambda v: v < 235, lambda v: v > 20):
        content = luma.point(lambda v: 255 if foreground(v) else 0)
        candidates.add(_split_mask(ImageChops.darker(content, alpha)))
    candidates.discard(None)
    if not candidates and alpha.getextrema()[0] == 255:
        # Only infer a coloured background when all four corners agree.
        corners = [image.getpixel((x, y))[:3] for x in (0, image.width-1)
                   for y in (0, image.height-1)]
        color = corners[0]
        if (max(color) > 20 and min(color) < 235
                and all(_distance(c, color) <= 10 for c in corners)):
            # A flat border allows a tight colour match. JPEG chroma can
            # bleed across edges, but luminance must still agree.
            level = luma.getpixel((0, 0))
            flat = image.crop((0, 0, image.width, 1)).getcolors(1)
            tolerance = 18 if flat else 72
            mask = luma.point(lambda v: 255 if abs(v-level) > 18 else 0)
            for band, value in zip('RGB', color):
                plane = image.getchannel(band).point(
                    lambda v: 255 if abs(v-value) > tolerance else 0)
                mask = ImageChops.lighter(mask, plane)
            proposal = _split_mask(mask)
            if proposal:
                candidates.add(proposal)
    if len(candidates) != 1:
        return Assessment(Confidence.HOLD, '직사각형을 구분할 연속된 여백이 부족하거나 경계가 모호합니다.')
    boxes = candidates.pop()
    return Assessment(Confidence.REVIEW, f'사진 {len(boxes)}장의 경계와 제외 영역을 확인하세요.',
                      Collage(image.size, boxes))


def _framed_strip(size, boxes):
    """Require matching transverse edges, a complete frame and clear gutters."""
    for axis in (0, 1):
        cross = 1-axis
        edges = {(box[cross], box[cross+2]) for box in boxes}
        if len(edges) != 1:
            continue
        start, end = edges.pop()
        spans = sorted((box[axis], box[axis+2]) for box in boxes)
        margins = (start, size[cross]-end, spans[0][0], size[axis]-spans[-1][1])
        if min(margins) >= 2 and all(b[0]-a[1] >= 3 for a, b in zip(spans, spans[1:])):
            return True
    return False


def assess_auto_collage(image):
    """Promote only well-supported two-axis layouts or fully framed strips."""
    proposal = assess_collage(image)
    if not proposal.grid:
        return proposal
    collage = proposal.grid
    boxes = collage.boxes

    def review(reason):
        return Assessment(Confidence.REVIEW, reason, collage)

    cuts_across_both_axes = all(max(box[i] for box in boxes) >= min(box[i+2] for box in boxes)
                                for i in (0, 1))
    strip = len(boxes) < 3 or not cuts_across_both_axes
    if strip and not _framed_strip(image.size, boxes):
        return review('한 줄 배열의 외곽과 사진 간격을 직접 확인하세요.')
    area = sum((r-x)*(b-y) for x, y, r, b in boxes)
    if area < image.width*image.height*.65:
        return review('제외되는 면적이 커서 사진 누락 여부를 확인해야 합니다.')

    if image.mode != 'RGBA':
        image = image.convert('RGBA')
    # Every excluded pixel must be consistent with the same background.
    # Do not assume a border at the top left (a photograph can start there).
    excluded = Image.new('L', image.size, 255)
    draw = ImageDraw.Draw(excluded)
    for x, y, r, b in boxes:
        draw.rectangle((x, y, r-1, b-1), fill=0)
    stats = ImageStat.Stat(image, excluded)
    if stats.extrema[3][1] <= 8:
        content = image.getchannel('A').point(lambda v: 255 if v >= 192 else 0)
    else:
        if stats.extrema[3][0] < 248:
            return review('제외 영역에 투명도 차이가 있습니다.')
        luma = image.convert('L')
        low, high = ImageStat.Stat(luma, excluded).extrema[0]
        if high-low > 28:
            return review('여백의 밝기가 일정하지 않습니다.')
        level = (low+high)//2
        content = luma.point(lambda v: 255 if abs(v-level) >= 30 else 0)
        # Keep photo colours with similar luminance to the divider (e.g.
        # saturated blue on black). Allow JPEG colour bleed in the gutter.
        for band, value, (low, high) in zip('RGB', stats.median, stats.extrema):
            spread = max(value-low, high-value)
            if spread > 72:
                return review('여백의 색상이 일정하지 않습니다.')
            # A flat separator needs less colour tolerance than a JPEG edge.
            # Keep the entire measured background range out of the content.
            threshold = min(72, max(30, spread+12))
            contrast = image.getchannel(band).point(lambda v: 255 if abs(v-value) > threshold else 0)
            content = ImageChops.lighter(content, contrast)

    # Reject weak edges and nearly complete dividers left inside a proposed
    # rectangle (e.g. a broken separator that joined two photos).
    for x, y, r, b in boxes:
        with content.crop((x, y, r, b)) as tile:
            for size in ((1, tile.height), (tile.width, 1)):
                profile = tile.resize(size, Image.Resampling.BOX).tobytes()
                if min(profile[0], profile[-1]) < (204 if strip else 153):
                    return review('사진 가장자리와 여백의 대비가 부족합니다.')
                if min(profile) < 26:
                    return review('영역 안에 추가 구분선이 의심됩니다.')
    return Assessment(Confidence.HIGH, '여백과 각 사진의 경계가 뚜렷합니다.', collage)


def _seams(image, box, vertical):
    """Locate abrupt, long transitions without assuming a solid gutter colour."""
    x, y, r, b = box
    length, cross = (r-x, b-y) if vertical else (b-y, r-x)
    if length < 56 or cross < 24:
        return ()
    # Keep full resolution across the seam, sample along it. Pillow performs
    # the pixel arithmetic in C even for large source images.
    size = (length, 128) if vertical else (128, length)
    strip = image.resize(size, Image.Resampling.NEAREST, box=box).convert('RGB')
    if vertical:
        strip = strip.transpose(Image.Transpose.TRANSPOSE)
    diff = ImageChops.difference(strip, ImageChops.offset(strip, 0, 1))
    red, green, blue = diff.split()
    delta = ImageChops.lighter(red, ImageChops.lighter(green, blue))

    def profile(plane):
        return plane.resize((1, length), Image.Resampling.BOX).tobytes()

    strength = profile(delta)
    support = profile(delta.point(lambda v: 255 if v >= 18 else 0))
    margin = max(24, length//14)
    hits = []
    for i in range(margin, length-margin):
        if strength[i] < 38 or support[i] < 195:
            continue
        nearby = strength[i-12:i-3] + strength[i+4:i+13]
        # Downsampling blends a seam into its neighbours. Relax local contrast
        # only near common divisions, still requiring high support along the cut.
        aligned = box == (0, 0, *image.size) and length <= 480 and any(
            abs(i - round(i*n/length)*length/n) <= 2 for n in (2, 3, 4))
        # Short cuts need stronger evidence away from those divisions.
        contrast = 1.75 if aligned else (4 if cross < 96 else 3)
        if strength[i] < contrast * sorted(nearby)[len(nearby)//2]:
            continue
        if hits and i-hits[-1][1] <= 2:
            hits[-1] = (hits[-1][0], i)
        else:
            hits.append((i, i))
    # Pair both edges of a separator. A single hard cut has
    # zero width. With antialiasing discard only the transition pixels.
    luminance = profile(strip.convert('L'))
    cuts = []
    start = x if vertical else y
    for left, right in hits:
        if right-left > 4:
            continue
        left += start
        right += start
        if cuts and left-cuts[-1][1] <= min(32, margin//2):
            band = luminance[cuts[-1][1]-start:left-start]
            # A coloured gutter can have the same mean as a textured tile.
            # Check the full sampled band for low variation on all channels.
            if len(band) >= 4 and (min(band[1:-1]) > 225 or max(band[1:-1]) < 30):
                # Ignore the two antialiased edges of a narrow separator.
                cuts[-1] = (cuts[-1][0], right)
                continue
            if band and (min(band) > 215 or max(band) < 40 or (
                    len(band) >= 2 and max(ImageStat.Stat(strip.crop(
                        (0, cuts[-1][1]-start, strip.width, left-start))).stddev) <= 15)):
                cuts[-1] = (cuts[-1][0], right)
                continue
        cuts.append((left, right))
    # JPEG may hide one edge of a narrow gutter against a similar colour.
    # Extend only a single cut bounded by textured content on both sides.
    if len(cuts) <= 11:
        for i, (a, b) in enumerate(cuts):
            if a != b:
                continue
            low = cuts[i-1][1] if i else start
            high = cuts[i+1][0] if i+1 < len(cuts) else start+length
            if min(a-low, high-a) >= 24:
                left, right = _flat_band(strip, a-start)
                cuts[i] = (start+left, start+right)
    return tuple(cuts)


def _flat_band(strip, cut):
    def spread(a, b):
        return max(ImageStat.Stat(strip.crop((0, a, strip.width, b))).stddev)

    left = right = cut
    while cut-left < 12 and spread(left-1, left) <= 15:
        left -= 1
    while right-cut < 12 and spread(right, right+1) <= 15:
        right += 1
    if (2 <= right-left < 12 and spread(left, right) <= 16 and
            min(spread(left-3, left), spread(right, right+3)) >= 24):
        return left, right
    return cut, cut


def _frame_spans(image, xs, ys):
    """Measure each outer edge against a uniform internal separator."""
    w, h = image.size
    if min(w, h) < 96:
        return xs, ys
    colors = []
    for spans, vertical in ((xs, True), (ys, False)):
        for (_, a), (b, _) in zip(spans, spans[1:]):
            if b-a < 2:
                continue
            mid = (a+b)//2
            box = (mid, 0, mid+1, h) if vertical else (0, mid, w, mid+1)
            sample = image.resize((1, 64) if vertical else (64, 1),
                                  Image.Resampling.NEAREST, box=box)
            stats = ImageStat.Stat(sample)
            if max(stats.stddev[:3]) <= 16:
                colors.append(stats.mean[:3])
    if not colors or any(_distance(c, colors[0]) > 28 for c in colors):
        return xs, ys
    limit = min(32, min(w, h)//16)

    def width(box, vertical, reverse):
        size = (limit, 64) if vertical else (64, limit)
        strip = image.resize(size, Image.Resampling.NEAREST, box=box)
        if vertical:
            strip = strip.transpose(Image.Transpose.TRANSPOSE)
        pixels = strip.load()
        partial = False
        for depth in range(limit):
            pos = limit-1-depth if reverse else depth
            hits = sum(_distance(pixels[i, pos][:3], colors[0]) <= 32 for i in range(64))
            if hits < 54:
                # One antialiased pixel may sit between margin and photo.
                if depth and not partial and hits > 16 and depth+1 < limit:
                    partial = True
                    continue
                # A gradual sky gradient can leave the colour tolerance
                # without a real border. Require an actual transition.
                inner = pos + (1 if reverse else -1) * min(2, depth)
                if depth and sum(_distance(pixels[i, pos][:3], pixels[i, inner][:3]) >= 12
                                 for i in range(64)) < 10:
                    return 0
                return depth
        return 0

    left = width((0, 0, limit, h), True, False)
    right = width((w-limit, 0, w, h), True, True)
    top = width((0, 0, w, limit), False, False)
    bottom = width((0, h-limit, w, h), False, True)

    def trim(spans, start, end):
        return tuple((max(a, start), min(b, end)) for a, b in spans)

    return trim(xs, left, w-right), trim(ys, top, h-bottom)


def _reduced_boxes(image):
    """Compare at a second resolution without recursing or cropping resized pixels."""
    w, h = image.size
    if min(w, h) < 112:
        return ()
    reduced = image.resize((w//2, h//2), Image.Resampling.LANCZOS)
    scene = _scene_layout(reduced, refine=False)
    if not scene:
        return ()
    grid = scene.grid
    dims = grid.dimensions if isinstance(grid, MeasuredGrid) else ()
    boxes = grid.layout(reduced.size, *dims).boxes
    return tuple(tuple(round(v * image.size[i % 2] / reduced.size[i % 2])
                       for i, v in enumerate(box)) for box in boxes)


def _matches(boxes, reference, tolerance):
    return len(boxes) == len(reference) and all(
        abs(u-v) <= tolerance for a, b in zip(boxes, reference) for u, v in zip(a, b))


def _supported_cut(image, box, vertical, cut):
    """Require a sustained local contrast peak across a possible blurred seam."""
    a, b, c, d = box
    if vertical:
        a, b, c, d = b, a, d, c
    if min(c-a, cut-b, d-cut) < 24:
        return False
    pixels = image.load()
    samples = _samples(a, c)

    def contrast(y):
        def pixel(x, pos):
            return pixels[pos, x] if vertical else pixels[x, pos]
        return [_distance(pixel(x, y-2), pixel(x, y+1)) for x in samples]

    background = sum(contrast(cut-7) + contrast(cut+7)) / (2*len(samples))
    for y in range(cut-1, cut+2):
        values = contrast(y)
        if (sum(v >= 18 for v in values) >= .75*len(samples)
                and sum(values) >= max(30, 2.5*background)*len(samples)):
            return True
    return False


def _middle_split(image, columns):
    """Bridge a missing middle cut only with local and second-scale evidence."""
    if len(columns) != 3 or [len(col) for col in columns] != [2, 1, 2]:
        return None
    left, middle, right = columns
    if any(abs(left[i][j]-right[i][j]) > 2 for i, j in ((0, 3), (1, 1))):
        return None
    x, y, r, b = middle[0]
    end = round((left[0][3]+right[0][3])/2)
    start = round((left[1][1]+right[1][1])/2)
    if start-end > 2 or not _supported_cut(image, middle[0], False, end):
        return None
    boxes = (left[0], (x, y, r, end), right[0], left[1], (x, start, r, b), right[1])
    if _matches(boxes, _reduced_boxes(image), 3):
        return boxes


def _tee_candidate(image, pair, triple):
    """Retain one panel intact. Confirm the split inside the other at both scales."""
    for i, intact in enumerate(pair):
        for j, candidate in enumerate(triple):
            if not _matches([intact], [candidate], 2):
                continue
            parts = [box for k, box in enumerate(triple) if k != j]
            vertical = parts[0][2] <= parts[1][0]
            first, last = sorted(parts, key=lambda box: box[0 if vertical else 1])
            parent = pair[1-i]
            if not _matches([parent], [(*first[:2], *last[2:])], 2):
                continue
            axis = 1 if vertical else 0
            if any(abs(part[k]-parent[k]) > 2 for part in parts for k in (axis, axis+2)):
                continue
            cut = first[2 if vertical else 3]
            if (_supported_cut(image, parent, vertical, cut)
                    and _matches(triple, _reduced_boxes(image), 3)):
                return True
    return False


def _confirmed_stack(image, box, vertical, cuts):
    """Verify multiple local dividers on a smaller crop and on both original sides."""
    x, y, r, b = box
    offset = x if vertical else y
    length = (r-x) if vertical else (b-y)
    # Keep original coordinates for export. Limit the cross-axis sample size.
    extent = round(length * .75)
    size = (extent, min(b-y, 128)) if vertical else (min(r-x, 128), extent)
    with image.resize(size, Image.Resampling.BOX, box=box) as reduced:
        check = _seams(reduced, (0, 0, *size), vertical)
    if len(cuts) != len(check):
        return False
    for (a, end), pair in zip(cuts, check):
        if any(abs(pos-offset-round(value*length/extent)) > 2
               for pos, value in zip((a, end), pair)):
            return False
        # Matching shelf colours alone cannot confirm separate photographs.
        points = _samples(y, b) if vertical else _samples(x, r)
        pixels = image.load()
        if vertical:
            across = [_distance(pixels[a-4, i], pixels[end+3, i]) for i in points]
        else:
            across = [_distance(pixels[i, a-4], pixels[i, end+3]) for i in points]
        if sum(delta >= 32 for delta in across) < .65*len(points):
            return False
    return True


def _nested_panels(image, boxes, vertical, separator):
    """One extra level inside a strip, with a matching, solid divider."""
    a, b = separator
    if not 2 <= b-a <= 32 or not 3 <= len(boxes) <= 12:
        return boxes

    def band(box, lo, hi):
        x, y, r, bottom = box
        mid = (lo+hi)//2
        region = (mid, y, mid+1, bottom) if vertical else (x, mid, r, mid+1)
        sample = image.resize((1, 64) if vertical else (64, 1),
                              Image.Resampling.NEAREST, box=region)
        stat = ImageStat.Stat(sample)
        if max(stat.stddev[:3]) <= 18:
            return stat.mean[:3]

    color = band((0, 0, *image.size), a, b)
    if color is None:
        return boxes
    result = []
    for box in boxes:
        x, y, r, bottom = box
        cuts = _seams(image, box, vertical)
        if not 1 <= len(cuts) <= 3:
            result.append(box)
            continue
        inks = [band(box, lo, hi) if 2 <= hi-lo <= 32 else None for lo, hi in cuts]
        if (any(ink is None or _distance(color, ink) > 32 for ink in inks)
                or (len(cuts) > 1 and not _confirmed_stack(image, box, vertical, cuts))):
            result.append(box)
            continue
        start, end = (x, r) if vertical else (y, bottom)
        for lo, hi in (*cuts, (end, end)):
            result.append((start, y, lo, bottom) if vertical else (x, start, r, lo))
            start = hi
    return result


def _band_candidate(image, vertical, a, b, lo, hi):
    """Look for a uniform strip ending at a second, weaker transition."""
    # Sample along a separator, never across its width. Ignore the junctions
    # at either end where JPEG chroma bleed is strongest.
    if hi-lo < 48 or b-a > 24:
        return None
    lo += 4
    hi -= 4
    pad = 14
    box = (a-pad, lo, b+pad, hi) if vertical else (lo, a-pad, hi, b+pad)
    length = b-a+2*pad
    strip = image.resize((length, 48) if vertical else (48, length),
                         Image.Resampling.NEAREST, box=box).convert('RGB')
    if vertical:
        strip = strip.transpose(Image.Transpose.TRANSPOSE)
    pixels = strip.load()

    def line(pos):
        return [pixels[i, pos-a+pad] for i in range(48)]

    if b-a >= 3:
        stats = ImageStat.Stat(strip.crop((0, pad+1, 48, length-pad-1)))
        if max(stats.stddev) <= 15:
            return a, b, stats.mean
        return None

    def probe(start, step):
        # Avoid using the blended first row as the colour reference.
        core = line(start+step)
        color = tuple(sorted(ch)[24] for ch in zip(*core))
        if sum(_distance(p, color) <= 18 for p in core) < 42:
            return None
        # A textured first line belongs to the photo, not to a separator.
        if sum(_distance(p, color) <= 55 for p in line(start)) < 32:
            return None
        for depth in range(2, 13):
            pos = start+step*depth
            sample = line(pos)
            if sum(_distance(p, color) <= 25 for p in sample) >= 36:
                continue
            if depth < 3:
                return None
            outside = line(pos+step)
            if sum(_distance(p, color) >= 32 for p in outside) < 32:
                return None
            inside = line(pos-step)
            if sum(_distance(p, q) >= 18 for p, q in zip(inside, outside)) < 24:
                return None
            return depth
        return None

    candidates = []
    for start, step in ((a, 1), (b-1, -1)):
        depth = probe(start, step)
        if depth:
            left, right = (a, a+depth) if step > 0 else (b-depth, b)
            stats = ImageStat.Stat(strip.crop((0, left-a+pad+1, 48, right-a+pad-1)))
            if max(stats.stddev) <= 16:
                candidates.append((left, right, stats.mean))
    return candidates[0] if len(candidates) == 1 else None


def _refine_bands(image, boxes, xs, ys, seams):
    """Require a perpendicular, colour-matched band at a T or crossing."""
    if not any(b-a < 3 for _, a, b, _, _ in seams):
        return boxes, xs, ys
    bands = {}
    for seam in seams:
        candidate = _band_candidate(image, *seam)
        if candidate:
            bands[seam] = candidate
    refined = [list(box) for box in boxes]
    for (vertical, a, b, lo, hi), (left, right, color) in bands.items():
        if (a, b) == (left, right):
            continue
        if not any(v != vertical and lo <= y and x <= hi and start <= b and a <= end
                   and _distance(color, ink) <= 24
                   for (v, x, y, start, end), (_, _, ink) in bands.items()):
            continue
        axis = 0 if vertical else 1
        for box in refined:
            if box[1-axis] >= lo and box[3-axis] <= hi:
                if box[axis+2] == a:
                    box[axis+2] = left
                if box[axis] == b:
                    box[axis] = right
    if any(min(r-x, b-y) < 24 for x, y, r, b in refined):
        return boxes, xs, ys
    if min(len(xs), len(ys)) > 1:
        xs = tuple((x, r) for x, _, r, _ in refined[:len(xs)])
        ys = tuple((y, b) for _, y, _, b in refined[::len(xs)])
    return [tuple(box) for box in refined], xs, ys


def _reject_scene(trace, reason, image=None, boxes=None):
    if trace is not None:
        rejected = Collage(image.size, tuple(boxes)) if boxes else None
        trace.append(('scene', Assessment(Confidence.HOLD, reason, rejected)))
    return None


def _scene_layout(image, *, refine=True, trace=None, retry=False):
    """Try edge-to-edge photo sheets and T junctions on opaque inputs."""
    w, h = image.size
    if min(w, h) < 56 or w*h > 40_000_000 or max(w, h) > 65535:
        return _reject_scene(trace, '사진 경계 분석 크기 범위를 벗어났습니다.')
    if image.getchannel('A').getextrema()[0] != 255:
        return _reject_scene(trace, '투명 영역이 있습니다.')

    seams = []

    def spans(box, vertical):
        lo, hi = (box[0], box[2]) if vertical else (box[1], box[3])
        cuts = _seams(image, box, vertical)
        start, end = (box[1], box[3]) if vertical else (box[0], box[2])
        seams.extend((vertical, a, b, start, end) for a, b in cuts)
        return tuple(zip([lo]+[b for a, b in cuts], [a for a, b in cuts]+[hi]))

    full = (0, 0, w, h)
    xs, ys = spans(full, True), spans(full, False)
    if max(len(xs), len(ys)) > 12:
        return _reject_scene(trace, '한 방향에서 영역이 12개를 넘습니다.')
    if len(xs) == len(ys) == 1:
        return _reject_scene(trace, '전체를 가르는 경계가 없습니다.')
    xs, ys = _frame_spans(image, xs, ys)
    boxes = []
    if len(xs) > 1 and len(ys) > 1:
        boxes = [(x, y, r, b) for y, b in ys for x, r in xs]
    elif len(xs) > 1:
        columns = []
        for x, r in xs:
            bounds = (x, ys[0][0], r, ys[0][1])
            columns.append([(x, y, r, b) for y, b in spans(bounds, False)])
        repaired = _middle_split(image, columns) if refine else None
        if repaired:
            return _validated_scene(image, repaired, xs, ys, trace)
        boxes = [box for column in columns for box in column]
    else:
        for y, b in ys:
            bounds = (xs[0][0], y, xs[0][1], b)
            boxes.extend((x, y, r, b) for x, r in spans(bounds, True))
    if min(len(xs), len(ys)) == 1:
        vertical = len(xs) > 1
        axis = xs if vertical else ys
        boxes = _nested_panels(image, boxes, vertical, (axis[0][1], axis[1][0]))
    if refine and 3 <= len(boxes) <= 144:
        boxes, xs, ys = _refine_bands(image, boxes, xs, ys, seams)
    result = _validated_scene(image, boxes, xs, ys, trace)
    if result is None and retry:
        return _retry_held(image, boxes, trace)
    return result


def _validated_scene(image, boxes, xs, ys, trace=None):
    # Require evidence in both directions. A horizon or a lone stripe
    # through a photograph never suffices.
    if not 3 <= len(boxes) <= 144 or len(boxes) == max(len(xs), len(ys)):
        return _reject_scene(trace, '두 방향에서 3~144개 영역을 확인하지 못했습니다.', image, boxes)
    for box in boxes:
        x, y, r, b = box
        if min(r-x, b-y) < 24:
            return _reject_scene(trace, '24px 미만인 영역이 있습니다.', image, boxes)
        sample = image.resize((32, 32), Image.Resampling.NEAREST, box=box)
        if max(ImageStat.Stat(sample).stddev[:3]) < 15:
            return _reject_scene(trace, '영역의 색상 변화가 부족합니다.', image, boxes)
    if MeasuredGrid.near_equal(xs) and MeasuredGrid.near_equal(ys) and min(len(xs), len(ys)) > 1:
        grid = MeasuredGrid(image.size, xs, ys)
    else:
        grid = Collage(image.size, tuple(sorted(boxes, key=lambda box: (box[1], box[0]))))
    result = Assessment(Confidence.HIGH, '두 방향의 선명한 사진 경계를 찾았습니다.', grid)
    if trace is not None:
        trace.append(('scene', result))
    return result


def _retry_edges(image, boxes):
    """Require a solid gutter and distinct content on both sides of every seam."""
    edges = list(_adjacent_edges(boxes))
    if len(edges) != len(boxes) or len({edge[0] for edge in edges}) != 2:
        return False
    pixels = image.load()
    colors = []
    for vertical, a, b, lo, hi in edges:
        points = _samples(lo+3, hi-3)

        def line(pos):
            return [pixels[pos, i] if vertical else pixels[i, pos] for i in points]

        middle = line((a+b)//2)
        color = tuple(sorted(ch)[len(points)//2] for ch in zip(*middle))
        colors.append(color)
        if sum(_distance(p, color) <= 25 for p in middle) < .85*len(points):
            return False
        for pos in (a-2, b+1):
            if sum(_distance(p, color) > 25 for p in line(pos)) < .75*len(points):
                return False
        # An uninterrupted scene seen through a window often has excellent
        # contrast against the bars but matching pixels across them.
        unlike = sum(_distance(p, q) >= 32 for p, q in zip(line(a-4), line(b+3)))
        if unlike < .65*len(points):
            return False
    return all(_distance(color, colors[0]) <= 28 for color in colors)


def _retry_held(image, rejected, trace):
    """Revisit narrow extra panels, retaining only original-resolution coordinates."""
    w, h = image.size
    # Limit full-resolution median filtering to bounded, ambiguous layouts.
    if w*h > 4_000_000 or not 4 <= len(rejected) <= 9:
        return None
    boxes = []
    for box in rejected:
        x, y, r, b = box
        short = min(r-x, b-y)
        if short >= 40:
            boxes.append(box)
        elif not 2 <= short <= 16:
            return None
        elif (r-x == short and (x == 0 or r == w)) or (b-y == short and (y == 0 or b == h)):
            return None
    if len(boxes) not in (3, 4) or len(boxes) == len(rejected):
        return None
    boxes = tuple(sorted(boxes, key=lambda box: (box[1], box[0])))
    if not _retry_edges(image, boxes):
        if trace is not None:
            trace.append(('retry_edges', Assessment(Confidence.HOLD, '구분선과 양쪽 사진의 차이가 불충분합니다.')))
        return None
    grid = Collage(image.size, boxes)

    # Only the original boxes can be promoted to automatic export.
    confirmed = False
    conflict = None
    for stage in ('retry_scaled', 'retry_median'):
        if stage == 'retry_scaled':
            sample = image.resize((round(w*.75), round(h*.75)), Image.Resampling.BICUBIC)
        else:
            sample = image.filter(ImageFilter.MedianFilter(3))
        with sample:
            result = _scene_layout(sample)
            if not result:
                if trace is not None:
                    trace.append((stage, Assessment(Confidence.HOLD, '교차 검증 후보가 없습니다.')))
                continue
            candidate = result.grid
            dims = candidate.dimensions if isinstance(candidate, MeasuredGrid) else ()
            raw = candidate.layout(sample.size, *dims).boxes
            mapped = tuple(tuple(round(v*image.size[i % 2]/sample.size[i % 2])
                                 for i, v in enumerate(box)) for box in raw)
            agrees = _matches(boxes, mapped, 2)
            if agrees:
                confirmed = True
            else:
                conflict = Collage(image.size, mapped)
            if trace is not None:
                reason = '원본과 일치합니다.' if agrees else '원본과 경계가 다릅니다.'
                trace.append((stage, Assessment(Confidence.REVIEW, reason, Collage(image.size, mapped))))
    if not confirmed:
        return None
    if conflict:
        return Assessment(Confidence.REVIEW, '재검사 결과가 서로 다릅니다. 분할 영역을 확인하세요.',
                          grid, alternative=conflict)
    return Assessment(Confidence.HIGH, '좁은 구분선을 원본과 재검사 이미지에서 확인했습니다.', grid)


def _unified_candidate(image, trace=None):
    """Prefer validated dividers. Never upgrade a tentative regular grid."""
    grid = assess_grid(image)
    if trace is not None:
        trace.append(('grid', grid))
    if grid.broken_divider or grid.confidence is not Confidence.HOLD:
        return grid
    collage = assess_auto_collage(image)
    if trace is not None:
        trace.append(('collage', collage))
    if collage.confidence is Confidence.HIGH:
        return collage
    rgba = image if image.mode == 'RGBA' else image.convert('RGBA')
    scene = _scene_layout(rgba, trace=trace, retry=collage.confidence is Confidence.HOLD)
    if collage.confidence is Confidence.REVIEW:
        # Soft white gutters can yield a low-contrast mask. Only accept
        # when independent edge measurements confirm every rectangle.
        if not scene:
            return collage
        measured = scene.grid
        if isinstance(measured, Collage):
            if len(collage.grid.boxes) == 2 and len(measured.boxes) == 3:
                if _tee_candidate(rgba, collage.grid.boxes, measured.boxes):
                    return Assessment(Confidence.HIGH, '두 해상도에서 T자 경계를 확인했습니다.', measured)
                return Assessment(Confidence.REVIEW, '두 장과 세 장 후보를 이 파일만 조정에서 비교하세요.',
                                  collage.grid, alternative=measured)
            pairs = list(zip(measured.boxes, collage.grid.boxes))
            if (len(measured.boxes) != len(collage.grid.boxes)
                    or any(abs(u-v) > 2 for a, b in pairs for u, v in zip(a, b))):
                return collage
            trimmed = tuple((max(a[0], b[0]), max(a[1], b[1]),
                             min(a[2], b[2]), min(a[3], b[3])) for a, b in pairs)
            return Assessment(Confidence.HIGH, '사진 경계와 여백 위치가 일치합니다.',
                              Collage(image.size, trimmed))
        boxes = measured.layout(image.size, *measured.dimensions).boxes
        if len(boxes) != len(collage.grid.boxes):
            return collage
        xs = list(measured.xs)
        ys = list(measured.ys)
        for i, (a, b) in enumerate(zip(boxes, collage.grid.boxes)):
            if any(abs(u-v) > (10 if u == edge else 2)
                   for u, v, edge in zip(a, b, (0, 0, *image.size))):
                return collage
            row, col = divmod(i, len(xs))
            xs[col] = max(xs[col][0], b[0]), min(xs[col][1], b[2])
            ys[row] = max(ys[row][0], b[1]), min(ys[row][1], b[3])
        if not all(MeasuredGrid.near_equal(axis) for axis in (xs, ys)):
            return collage
        return Assessment(Confidence.HIGH, '사진 경계와 여백 위치가 일치합니다.',
                          MeasuredGrid(image.size, tuple(xs), tuple(ys)))
    return scene or grid


def _continuous_cross(image, grid):
    """A dark window frame can divide one continuous view into four panes."""
    if min(image.size) < 96:
        return False
    if isinstance(grid, MeasuredGrid):
        xs, ys = grid.xs, grid.ys
    else:
        xs = sorted(set((l, r) for l, t, r, b in grid.boxes))
        ys = sorted(set((t, b) for l, t, r, b in grid.boxes))
    if len(xs) != 2 or len(ys) != 2:
        return False

    def profile(start, end, vertical):
        w, h = image.size
        box = (start, 0, end, h) if vertical else (0, start, w, end)
        size = (1, 16) if vertical else (16, 1)
        return image.resize(size, Image.Resampling.BOX, box=box).convert('RGB')

    dark = False
    aligned_total = control_total = 0
    for axis, vertical in ((xs, True), (ys, False)):
        a, b = axis[0][1], axis[1][0]
        if min(a-axis[0][0], axis[1][1]-b) < 16 or b-a > 20:
            return False
        if b-a >= 2:
            bar = profile(a, b, vertical)
            dark |= max(bar.getextrema()[i][1] for i in range(3)) < 80
        # JPEG can leave just one edge detectable on the other axis.
        pad = 2 if a != b else 8
        left = profile(a-pad-6, a-pad, vertical)
        right = profile(b+pad, b+pad+6, vertical)
        if max(ImageStat.Stat(left).stddev) < 12:
            continue
        # Compare matching strips with the same strips spatially misaligned.
        shifted = ImageChops.offset(right, 0, 5) if vertical else ImageChops.offset(right, 5, 0)
        aligned_total += sum(ImageStat.Stat(ImageChops.difference(left, right)).mean)
        control_total += sum(ImageStat.Stat(ImageChops.difference(left, shifted)).mean)
    return dark and aligned_total < .75 * control_total


def _adjacent_edges(boxes, *, minimum=2):
    """Shared subsegments of a divider, including partial T junctions."""
    for vertical in (True, False):
        axis = 0 if vertical else 1
        other = 1-axis
        for left in boxes:
            a = left[axis+2]
            if a-left[axis] < 20:
                continue
            for right in boxes:
                b = right[axis]
                if not minimum <= b-a <= 24 or right[axis+2]-b < 20:
                    continue
                lo = max(left[other], right[other])
                hi = min(left[other+2], right[other+2])
                if hi-lo >= 40:
                    yield vertical, a, b, lo, hi


def _strip_evidence(image, vertical, a, b, lo, hi):
    """Compare colour and luminance contours with a spatially shifted control."""
    def strip(start, end):
        box = (start, lo, end, hi) if vertical else (lo, start, hi, end)
        sample = image.resize((1, 24) if vertical else (24, 1), Image.Resampling.BOX, box=box)
        return sample.convert('RGB')

    def difference(first, second):
        return sum(ImageChops.difference(first, second).tobytes()) / 72

    def contours(sample):
        grey = sample.convert('L').tobytes()
        return [y-x for x, y in zip(grey, grey[1:])]

    scores = []
    for width in (4, 16):
        left, right = strip(a-width-2, a-2), strip(b+2, b+width+2)
        aligned = difference(left, right)
        shifted = sum(difference(left, ImageChops.offset(right, 0, n) if vertical else
                                 ImageChops.offset(right, n, 0)) for n in (6, 12, 18)) / 3
        edge = sum(abs(x-y) for x, y in zip(contours(left), contours(right))) / 23
        # Similar material can change brightness without changing hue.
        def chroma(sample):
            return sample.convert('YCbCr').split()[1:]
        chroma_delta = sum(sum(ImageChops.difference(x, y).tobytes())
                           for x, y in zip(chroma(left), chroma(right))) / 48
        scores.append((aligned, shifted, edge, chroma_delta))
    dark = max(strip(a, b).tobytes()) < 85
    return dark, scores


def _matching_depths(image, vertical, a, b, lo, hi):
    """Look beyond a possibly underestimated bar at two distances."""
    pixels = image.load()
    along = _samples(lo+5, hi-5)

    def line(pos):
        return [pixels[pos, i] if vertical else pixels[i, pos] for i in along]

    def matches(left, right):
        return sum(_distance(p, q) <= 22 for p, q in zip(left, right))

    textured = True
    for depth in (10, 14):
        left, right = line(a-1-depth), line(b+depth)
        aligned = matches(left, right)
        if aligned < .55*len(along):
            return False, False
        # A nearly solid background matches even after a spatial shift.
        shift = len(along)//3
        control = matches(left, right[shift:]+right[:shift])
        textured &= aligned-control >= .3*len(along)
    return True, textured


def _continuous_scene(image, grid):
    if min(image.size) < 96:
        return False
    dims = grid.dimensions if isinstance(grid, MeasuredGrid) else ()
    boxes = grid.layout(image.size, *dims).boxes
    if not 3 <= len(boxes) <= 36:
        return False
    aligned = [0, 0]
    textured = dark_count = related = muted = total = 0
    matching = detailed = 0
    for vertical, a, b, lo, hi in _adjacent_edges(boxes, minimum=0):
        if len(boxes) <= 6:
            similar, distinctive = _matching_depths(image, vertical, a, b, lo, hi)
            matching += similar
            detailed += distinctive
            if matching >= 2 and detailed:
                return True
        if b-a < 2:
            continue
        dark, scores = _strip_evidence(image, vertical, a, b, lo, hi)
        total += 1
        dark_count += dark
        # The stem of a T has just one shared segment. Strongly matching
        # contours across this short divider suggest one uninterrupted panel.
        if (len(boxes) == 3 and hi-lo < .85 * (image.height if vertical else image.width)
                and all(control >= 20 and delta < .35*control and edge < 8
                        for delta, control, edge, _ in scores)):
            return True
        # Require variation along the line. Two solid tiles are not evidence.
        if all(control >= 8 and delta < .45*control and edge < 18
               for delta, control, edge, _ in scores):
            aligned[int(vertical)] += 1
        if all(control >= 12 for _, control, _, _ in scores):
            textured += 1
        if any(control >= 12 and delta < .75*control for delta, control, _, _ in scores):
            related += 1
        if all(delta < 45 and 3 < edge < 18 and chroma < 8
               for delta, _, edge, chroma in scores):
            muted += 1

    if sum(aligned) >= 2:
        return True
    # Broad dark bars can obscure fine detail. Require several independent
    # matches and texture on both axes before requesting a manual check.
    return (total >= 3 and dark_count == total and
            ((textured >= 3 and related >= 2) or muted == total))


def assess_unified(image, *, trace=None):
    """Append attempted stages only when a local evaluator requests them."""
    result = _unified_candidate(image, trace)
    if trace is not None:
        trace.append(('candidate', result))
    if result.confidence is Confidence.HIGH and (
            _continuous_cross(image, result.grid) or _continuous_scene(image, result.grid)):
        result = Assessment(Confidence.REVIEW,
                            '창틀처럼 선 양쪽의 장면이 이어집니다. 이 파일만 조정에서 영역을 확인하세요.', result.grid)
    if trace is not None:
        trace.append(('final', result))
    return result
