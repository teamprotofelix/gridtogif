"""Pixel-accurate grid inspection, independent of Tk."""
from PIL import Image, ImageDraw

from gif_grid import MeasuredGrid


def boundary_points(layout):
    """Visit every grid intersection, including the four outer corners."""
    xs = [box[0] for box in layout.boxes[:layout.cols]] + [layout.boxes[-1][2]]
    ys = [box[1] for box in layout.boxes[::layout.cols]] + [layout.boxes[-1][3]]
    return [(x, y) for y in ys for x in xs]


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


def _profile(image, horizontal):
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
        flat = channels[3][trim] >= 248 and all(
            ch[-1-trim]-ch[trim] <= 22 for ch in channels[:3])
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
    if min(sizes) < 8 or max(sizes)-min(sizes) > 1:
        return None
    gap = min(b-a for a, b, _ in bands)
    if _hidden_dividers(lines, spans, color, gap):
        return None
    return spans


def detect_measured(image):
    """Measure each straight divider and each outside edge independently."""
    if max(image.size) > 65535:
        return None
    if image.mode != 'RGBA':
        image = image.convert('RGBA')
    axes = []
    for horizontal in (False, True):
        lines = _profile(image, horizontal)
        candidates = []
        for count in range(2, 13):
            bands = _bands(lines, count)
            if bands:
                candidates.append((lines, bands, count))
        if len(candidates) != 1:
            return None
        axes.append(candidates[0])
    color = axes[0][1][0][2]
    xs, ys = (_content_intervals(lines, bands, color) for lines, bands, _ in axes)
    if not xs or not ys:
        return None
    if _equal_cells(xs, ys):
        return MeasuredGrid(image.size, xs, ys)

    # JPEG noise can shift an outside edge by one pixel. Only correct the
    # outside edges when the uniform model fits without moving any divider.
    margins = _measure(axes)
    if margins:
        outer, gap = margins
        xs = _correct_edges(xs, image.width, outer)
        ys = _correct_edges(ys, image.height, outer)
        grid = MeasuredGrid(image.size, xs, ys)
        if _equal_cells(xs, ys) and grid.uniform() == (outer, gap):
            return grid
    return None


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
