"""Exercise the real UI, preview workers, encoders and decoders in an isolated process."""
from hashlib import sha256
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
            for button in [*app.tabs, app.record_btn]:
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

    def verify(path, fmt, size, frames=1, expected=None):
        with Image.open(path) as output:
            if (output.format, output.size, output.n_frames) != (fmt, size, frames):
                raise RuntimeError(f'Unexpected output {path}: {output.format}, {output.size}, {output.n_frames}')
            for index in range(frames):
                output.seek(index)
                output.load()
                if frames > 1:
                    if output.info.get('duration') != 200:
                        raise RuntimeError(f'Frame duration {path}, index {index}')
                    expected = crops[index]
                if output.convert('RGBA').tobytes() != expected.convert('RGBA').tobytes():
                    raise RuntimeError(f'Pixel mismatch {path}, index {index}')

    crops = [image.crop((x, y, x+64, y+48)) for y in (0, 52) for x in (0, 68)]
    app.select_tab(0)
    app.add_files([source])
    wait(lambda: app.preview_digest and len(app.order) == 4)
    save(app.single_btn)
    item = app.work.items[app.current]
    animated = item.result
    verify(animated, 'GIF', (64, 48), 4)
    app.select_tab(1)
    wait(lambda: app.visual_key and app.visual_key.settings.output == 'photos')
    save(app.single_btn)
    if len(item.photo_paths) != 4:
        raise RuntimeError('Missing split photos')
    for path, crop in zip(item.photo_paths, crops):
        verify(path, 'PNG', (64, 48), expected=crop)
    app.select_tab(2)
    app.sequence.add(item.photo_paths)
    wait(lambda: app.sequence.frames and not app.sequence.save_btn.instate(['disabled']))
    save(app.sequence.save_btn)
    verify(combined, 'GIF', (64, 48), 4)
    app.select_tab(3)
    app.thumbnails.add([source])
    app.thumbnails.limit.set('66')
    save(app.thumbnails.save_btn)
    thumbnail = folder/'테스트 사진_thumbnail.png'
    expected = image.convert('RGBA')
    expected.thumbnail((66, 66), Image.Resampling.LANCZOS)
    verify(thumbnail, 'PNG', (66, 50), expected=expected)

    # Include the new recovery menu in the frozen application test.
    def snapshot():
        return {p: (p.stat().st_mtime_ns, sha256(p.read_bytes()).digest())
                for p in folder.iterdir() if p.suffix in ('.gif', '.png')}

    before = snapshot()
    if len(before) != 8 or not app.checkpoint():
        raise RuntimeError('Unexpected file count or checkpoint failure')
    paths = item.photo_paths
    app.thumbnails.clear(reset=True)
    app.sequence.clear(reset=True)
    app.clear(reset=True)
    app.restore_workspace()
    root.update()
    restored = app.work.items[app.current]
    if (restored.state != '완료' or restored.photo_paths != paths or app.sequence.paths != list(paths)
            or app.thumbnails.results[source].output != thumbnail or snapshot() != before):
        raise RuntimeError('Recovery changed results or lost work')
    app.delete_workspace()
    if app.record_path.exists() or app.recording.get():
        raise RuntimeError('Recovery deletion failed')


def run(percent):
    if percent not in (100, 125, 150):
        raise ValueError('Unsupported scale')
    errors = []
    messagebox.askyesno = lambda *a, **kw: True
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
            # Exercise a live Tk scale change too. This is not an OS DPI event.
            for target in (150 if percent != 150 else 100, percent):
                root.tk.call('tk', 'scaling', target/75)
                root.update()
                check_layout(app)
            check_outputs(app, Path(tmp))
            if errors:
                raise RuntimeError(errors)
        finally:
            app.close()
    with Path('check.json').open('x', encoding='utf-8') as report:
        json.dump(dict(ready=ready, scale=percent, tabs=4, outputs=7, recovery=True, pixels=True,
                       frame_ms=200, tk_scale_switch=True), report)
