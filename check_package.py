"""Exercise the real UI, preview workers, encoders and decoders in an isolated process."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from tkinter import filedialog, messagebox

from PIL import Image

from app import App, tk


def visible(widget):
    if (not widget.winfo_ismapped() or widget.winfo_width() < widget.winfo_reqwidth()-1
            or widget.winfo_x()+widget.winfo_width() > widget.master.winfo_width()
            or widget.winfo_y()+widget.winfo_height() > widget.master.winfo_height()):
        raise RuntimeError(f'Clipped {widget} {widget.winfo_geometry()} in {widget.master.winfo_geometry()}'
                           f' requested {widget.winfo_reqwidth()}x{widget.winfo_reqheight()}')


def check_layout(app):
    root = app.root
    for size in ('850x610', '1120x760'):
        root.geometry(size)
        root.update()
        for i, tab in enumerate(app.tabs):
            root.focus_force()
            root.update()
            root.event_generate(f'<Control-Key-{i+1}>')
            root.update()
            if not tab.instate(['selected']):
                raise RuntimeError(f'Ctrl+{i+1} failed')
            for button in app.tabs:
                visible(button)
            if i < 2:
                for button in [*app.actions, app.options_btn, app.adjust_btn, app.single_btn,
                               app.save_btn, *app.mode_buttons, app.detection_combo]:
                    visible(button)
                folded = not app.options.winfo_manager()
                if folded:
                    app.toggle_settings()
                    root.update()
                for key in ('rows', 'cols', 'outer', 'gutter', 'limit', *(['duration', 'max_side'] if not i else [])):
                    visible(app.fields[key])
                if folded:
                    app.toggle_settings()
            else:
                panel = app.extra_panel
                visible(panel.save_btn)
                for control in panel.controls:
                    visible(control)
                if panel is app.sequence:
                    for field in panel.inputs:
                        visible(field)
        app.tabs[3].event_generate('<Right>')
        root.update()
        if not app.tabs[0].instate(['selected']):
            raise RuntimeError('Arrow navigation failed')


def check_outputs(app, folder):
    root = app.root
    source = folder/'테스트 사진.png'
    combined = folder/'사진 묶기.gif'
    filedialog.askdirectory = lambda **kwargs: str(folder)
    filedialog.asksaveasfilename = lambda **kwargs: str(combined)
    image = Image.new('RGB', (132, 100), 'white')
    colors = ['red', 'green', 'blue', 'orange']
    for i, color in enumerate(colors):
        x, y = (i % 2)*68, (i // 2)*52
        image.paste(color, (x, y, x+64, y+48))
    image.save(source)

    def wait(predicate):
        deadline = time.monotonic()+20
        while time.monotonic() < deadline:
            root.update()
            if predicate():
                return
            time.sleep(.01)
        raise RuntimeError(f'Timeout in {app.task.get()}')

    def save(button):
        button.invoke()
        if not app.busy:
            raise RuntimeError(f'Save did not start in {app.task.get()}')
        wait(lambda: not app.busy)

    def verify(path, fmt, size, frames=1):
        with Image.open(path) as output:
            if (output.format, output.size, output.n_frames) != (fmt, size, frames):
                raise RuntimeError(f'Unexpected output {path}: {output.format}, {output.size}, {output.n_frames}')
            for index in range(frames):
                output.seek(index)
                output.load()
                if frames > 1 and output.convert('RGB').getpixel((32, 24)) != image.getpixel(
                        (32+68*(index % 2), 24+52*(index // 2))):
                    raise RuntimeError(f'Frame order {path}, index {index}')

    app.select_tab(0)
    app.add_files([source])
    wait(lambda: app.preview_digest and len(app.order) == 4)
    save(app.single_btn)
    item = app.work.items[app.current]
    verify(item.result, 'GIF', (64, 48), 4)
    app.select_tab(1)
    wait(lambda: app.visual_key and app.visual_key.settings.output == 'photos')
    save(app.single_btn)
    if len(item.photo_paths) != 4:
        raise RuntimeError('Missing split photos')
    for path in item.photo_paths:
        verify(path, 'PNG', (64, 48))
    app.select_tab(2)
    app.sequence.add(item.photo_paths)
    wait(lambda: app.sequence.frames and not app.sequence.save_btn.instate(['disabled']))
    save(app.sequence.save_btn)
    verify(combined, 'GIF', (64, 48), 4)
    app.select_tab(3)
    app.thumbnails.add([source])
    app.thumbnails.limit.set('66')
    save(app.thumbnails.save_btn)
    verify(folder/'테스트 사진_thumbnail.png', 'PNG', (66, 50))


def run(percent):
    if percent not in (100, 125, 150):
        raise ValueError('Unsupported scale')
    errors = []
    messagebox.showinfo = lambda *a, **kw: None
    messagebox.showerror = messagebox.showwarning = lambda *a, **kw: errors.append(str(a))
    root = tk.Tk()
    root.report_callback_exception = lambda kind, exc, tb: errors.append(repr(exc))
    root.tk.call('tk', 'scaling', percent/75)
    with TemporaryDirectory(prefix='실행 확인 ') as tmp:
        app = App(root, Path(tmp)/'presets.json')
        try:
            root.update()
            ready = time.time()
            check_layout(app)
            check_outputs(app, Path(tmp))
            if errors:
                raise RuntimeError(errors)
        finally:
            app.close()
    with Path('check.json').open('x', encoding='utf-8') as report:
        json.dump(dict(ready=ready, scale=percent, tabs=4, outputs=7), report)
