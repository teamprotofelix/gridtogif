"""Measure Tk timer latency during 30 completed 4K preview switches."""
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from PIL import Image

from app import App, tk


def measure(folder):
    paths = [folder / 'a.png', folder / 'b.png']
    for path, color in zip(paths, ('red', 'blue')):
        Image.new('RGB', (3840, 2160), color).save(path)
    root = tk.Tk()
    app = App(root)
    root.update()
    app.add_files(paths)
    keys = list(app.work.items)
    delays = []
    count = 0
    previous = None

    def heartbeat():
        nonlocal previous
        now = perf_counter()
        if previous is not None:
            delays.append((now - previous) * 1000 - 50)
        previous = now
        root.after(50, heartbeat)

    def switch():
        nonlocal count
        count += 1
        app.tree.selection_set(keys[count % 2])
        root.after(10, ready)

    def ready():
        if app.current != keys[count % 2] or not app.preview_frames or app.refresh_job:
            root.after(10, ready)
        elif count == 30:
            root.after(60, root.quit)
        else:
            if count == 0:
                heartbeat()
            root.after(10, switch)

    root.after(250, ready)
    root.after(90000, root.quit)
    root.mainloop()
    app.close()
    assert count == 30 and delays and app.preview_frames
    p95 = sorted(delays)[ceil(len(delays) * 0.95) - 1]
    print(f'samples={len(delays)} p95={p95:.2f} ms max={max(delays):.2f} ms')


if __name__ == '__main__':
    with TemporaryDirectory() as directory:
        measure(Path(directory))
