"""Linux Tk benchmark. Run from the repository root under a display or Xvfb."""
import json
from pathlib import Path
import resource
from tempfile import TemporaryDirectory
import time
import tkinter as tk
from unittest.mock import patch

from PIL import Image

from thumbnail_panel import ThumbnailPanel
import thumbnails


def measure(root, folder, paths, cancel=False):
    folder.mkdir()
    panel = ThumbnailPanel(root, lambda busy: None, lambda path: None)
    panel.pack(fill='both', expand=True)
    panel.add(paths)
    root.update()
    attempts = 0
    publish = thumbnails.publish_new

    def counted(*args):
        nonlocal attempts
        attempts += 1
        return publish(*args)

    progress = []
    stopped = None
    with patch('thumbnails.publish_new', counted), patch('thumbnail_panel.filedialog.askdirectory',
                                                         return_value=str(folder)):
        start = time.perf_counter()
        panel.save_btn.invoke()
        while panel.export:
            root.update()
            panel.poll()
            value = int(panel.bar['value'])
            if not progress or progress[-1] != value:
                progress.append(value)
            if cancel and stopped is None and value >= 250 and panel.export:
                stopped = time.perf_counter()
                panel.stop_btn.invoke()
            if panel.export:
                time.sleep(.020)
        end = time.perf_counter()
    files = list(folder.glob('*.png'))
    assert progress == sorted(progress) and progress[-1] == len(files)
    assert (stopped and len(files) < len(paths)) if cancel else len(files) == len(paths)
    panel.shutdown()
    panel.destroy()
    return dict(seconds=round(end-start, 3), files=len(files), attempts=attempts,
                progress=progress, stop_ms=round(1000*(end-stopped), 1) if stopped else None,
                peak_mib=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024, 1))


def main():
    root = tk.Tk()
    root.geometry('850x610')
    try:
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            paths = []
            image = Image.new('RGB', (640, 360), '#527c91')
            for index in range(1000):
                source = base / str(index) / '여행.png'
                source.parent.mkdir()
                if paths:
                    source.write_bytes(paths[0].read_bytes())
                else:
                    image.save(source)
                paths.append(source)
            print(json.dumps([measure(root, base/'all', paths),
                              measure(root, base/'stop', paths, True)]))
    finally:
        root.destroy()


if __name__ == '__main__':
    main()
