"""Standalone ordered-photo workspace. Only the Tk thread touches widgets."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import ImageTk
from gif_grid import load_image, output_size, single_destination
from sequence import Sequence, SourceChanged, source_stamp, verify_sources
from worklist import folder_images


class PreviewCache:
    """Used only by the serial worker. Retain one canvas and the active files."""

    def __init__(self):
        self.tiles = {}
        self.geometry = None

    def prepare(self, seq, stop):
        stamps = []
        for path in seq.paths:
            if stop.is_set():
                return
            stamps.append(source_stamp(path))
        active = set(stamps)
        self.tiles = {k: v for k, v in self.tiles.items() if k in active}
        # Limit the whole preview to 12 MP, even with many large originals.
        bound = min(480, int((12_000_000 / len(stamps)) ** .5))
        first = stamps[0]
        if first not in self.tiles:
            with self.open(first) as source:
                size = seq.size(source.size)
                self.configure(size, bound, seq.background)
                self.store(seq, first, source)
        else:
            size = seq.size(self.tiles[first][0])
            self.configure(size, bound, seq.background)
        for stamp in stamps:
            if stop.is_set():
                return
            if stamp not in self.tiles:
                with self.open(stamp) as source:
                    self.store(seq, stamp, source)
        if stop.is_set():
            return
        verify_sources(stamps)
        return size, [self.tiles[k][1] for k in stamps], tuple(stamps)

    def configure(self, size, bound, background):
        self.thumb = output_size(size, bound)
        geometry = size, self.thumb, background
        if self.geometry != geometry:
            self.tiles.clear()
            self.geometry = geometry

    def open(self, stamp):
        try:
            return load_image(stamp[0])
        except Exception as exc:
            raise ValueError(f'{stamp[0].name} · 사진을 복원하거나 목록에서 제외하세요. {exc}') from exc

    def store(self, seq, stamp, source):
        tile = seq.render(source, self.thumb)
        verify_sources((stamp,))
        self.tiles[stamp] = source.size, tile


def check_photos(paths):
    for path in paths:
        try:
            with load_image(path):
                pass
        except Exception as exc:
            raise ValueError(f'사진을 읽을 수 없습니다.\n{path}\n{exc}') from exc


def choose_transfer(parent, count):
    dialog = tk.Toplevel(parent)
    dialog.title('사진 목록에 추가')
    dialog.transient(parent.winfo_toplevel())
    ttk.Label(dialog, text=f'기존 사진 {count}장을 어떻게 할까요?', padding=16).pack()
    bar = ttk.Frame(dialog, padding=(12, 0, 12, 12))
    bar.pack()
    choice = tk.StringVar(dialog)

    def finish(value):
        choice.set(value)
        dialog.destroy()

    for label, value in [('뒤에 추가', 'append'), ('목록 교체', 'replace'), ('취소', '')]:
        ttk.Button(bar, text=label, command=lambda v=value: finish(v)).pack(side='left', padx=3)
    dialog.bind('<Escape>', lambda e: finish(''))
    dialog.wait_visibility()
    dialog.grab_set()
    parent.wait_window(dialog)
    return choice.get()


class SequencePanel(ttk.Frame):
    def __init__(self, parent, lock):
        super().__init__(parent, padding=16)
        self.lock = lock
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.cache = PreviewCache()
        self.stamps = None
        self.future = self.export = self.timer = self.pending = None
        self.incoming = None
        self.fixed_size = self.preview_size = None
        self.pinned = tk.BooleanVar(self, False)
        self.paths = []
        self.frames = []
        self.index = self.display = 0
        self.stop = Event()
        self.controls = []
        self.duration = tk.StringVar(self, '200')
        self.limit = tk.StringVar(self, '1080')
        self.bg = tk.StringVar(self, '흰색')
        self.repeat = tk.StringVar(self, '무한 반복')
        top = ttk.Frame(self)
        top.pack(fill='x')
        for label, cmd in [('새 작업', lambda: self.clear(True)), ('사진 추가', self.choose),
                           ('폴더 추가', self.folder), ('선택 제외', self.remove),
                           ('목록 비우기', self.clear), ('다시 확인', self.refresh)]:
            self.button(top, label, cmd)
        ttk.Label(self, text='목록 위에서부터 한 장씩 재생합니다. 첫 사진의 비율에 맞추고 남는 공간은 배경색으로 채웁니다.',
                  style='Muted.TLabel').pack(anchor='w', pady=10)
        footer = ttk.Frame(self)
        footer.pack(side='bottom', fill='x', pady=(12, 0))
        self.save_btn = ttk.Button(footer, text='한 개의 GIF로 저장…', style='Primary.TButton',
                                   command=self.save)
        self.save_btn.pack(side='right')
        self.status = ttk.Label(footer, width=1)
        self.status.pack(side='left', fill='x', expand=True)
        left = ttk.Frame(self)
        left.pack(side='left', fill='y', padx=(0, 16))
        actions = ttk.Frame(left)
        actions.pack(fill='x', pady=(0, 6))
        self.button(actions, '↑ 위로', lambda: self.move(-1))
        self.button(actions, '↓ 아래로', lambda: self.move(1))
        self.button(actions, '역순', self.reverse)
        self.tree = ttk.Treeview(left, show='headings', columns=('n','file'), selectmode='browse', height=4)
        for col, title, width in [('n', '순서', 52), ('file', '사진', 260)]:
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width)
        scroll = ttk.Scrollbar(left, command=self.tree.yview)
        scroll.pack(side='right', fill='y')
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(fill='both', expand=True)
        self.tree.bind('<<TreeviewSelect>>', self.select)
        self.tree.bind('<Delete>', lambda e: self.remove() if not e.state & 5 else None)
        settings = ttk.LabelFrame(self, text='GIF 설정', padding=8)
        settings.pack(fill='x')
        self.inputs = []
        for i, (title, var, values) in enumerate([
                ('사진당 시간(ms)', self.duration, (20, 10000, 10)),
                ('반복', self.repeat, ('무한 반복', '한 번만')),
                ('최대 변(px)', self.limit, (0, 8192, 64)),
                ('배경', self.bg, ('흰색', '검정색'))]):
            row, col = divmod(i, 2)
            ttk.Label(settings, text=title).grid(row=row, column=col*2, sticky='w', pady=4)
            if len(values) == 3:
                field = ttk.Spinbox(settings, from_=values[0], to=values[1], increment=values[2],
                                    textvariable=var, width=7)
            else:
                field = ttk.Combobox(settings, values=values, state='readonly', textvariable=var, width=10)
            field.grid(row=row, column=col*2+1, padx=(6, 12))
            if var is self.limit:
                self.limit_input = field
            self.inputs.append(field)
            var.trace_add('write', self.timing if var in (self.duration, self.repeat) else self.refresh)
        self.pin = ttk.Checkbutton(settings, text='현재 크기 고정', variable=self.pinned,
                                   command=self.toggle_size)
        self.pin.grid(row=2, column=0, columnspan=2, sticky='w')
        self.size_note = ttk.Label(settings, style='Muted.TLabel')
        self.size_note.grid(row=2, column=2, columnspan=2, sticky='w')
        bar = ttk.Frame(self)
        bar.pack(side='bottom', fill='x', pady=(8, 0))
        self.play = self.button(bar, '재생', self.toggle)
        self.counter = ttk.Label(bar)
        self.counter.pack(side='right')
        self.canvas = tk.Canvas(self, width=1, height=1, bg='#202938', highlightthickness=0)
        self.canvas.pack(fill='both', expand=True, pady=(10, 0))
        self.canvas.bind('<Configure>', lambda e: self.draw())
        self.refresh()

    def button(self, row, title, command):
        button = ttk.Button(row, text=title, command=command, width=-1)
        button.pack(side='left', padx=(0, 6))
        self.controls.append(button)
        return button

    def choose(self):
        self.add(filedialog.askopenfilenames(filetypes=[('사진', '*.png *.jpg *.jpeg *.bmp *.webp')]))

    def folder(self):
        path = filedialog.askdirectory()
        if path:
            try:
                self.add(folder_images(path))
            except OSError as exc:
                messagebox.showerror('폴더 열기 실패', str(exc))

    def transfer(self, paths, on_success):
        if self.incoming or self.export:
            return
        choice = choose_transfer(self, len(self.paths)) if self.paths else 'replace'
        if not choice:
            return
        future = self.pool.submit(check_photos, paths)
        self.incoming = future, choice, paths, on_success
        self.lock(True)

    def finish_transfer(self):
        future, choice, paths, on_success = self.incoming
        self.incoming = None
        self.lock(False)
        try:
            future.result()
        except ValueError as exc:
            messagebox.showerror('사진 전달 실패', str(exc))
            return
        self.paths = (self.paths if choice == 'append' else []) + list(paths)
        self.index = 0
        self.rebuild()
        on_success()

    def toggle_size(self):
        self.fixed_size = self.preview_size if self.pinned.get() else None
        self.refresh()

    def sync_size(self):
        self.pin.state(['disabled' if self.export or not (self.preview_size or self.fixed_size)
                        else '!disabled'])
        self.limit_input.state(['disabled' if self.export or self.fixed_size else '!disabled'])
        self.size_note.configure(text='%d×%dpx 고정' % self.fixed_size if self.fixed_size
                                 else '최대 변 0 = 첫 사진 크기')

    def add(self, files):
        if not files or self.export:
            return
        self.paths.extend(Path(p) for p in files)
        self.rebuild()

    def rebuild(self):
        self.tree.delete(*self.tree.get_children())
        for i, path in enumerate(self.paths):
            self.tree.insert('', 'end', iid=str(i), values=(i+1, path.name))
        self.index = min(self.index, max(0, len(self.paths)-1))
        if self.paths:
            self.tree.selection_set(str(self.index))
            self.tree.see(str(self.index))
        self.refresh()

    def select(self, event):
        if self.tree.selection():
            self.pause()
            self.display = self.index = int(self.tree.selection()[0])
            self.draw()

    def move(self, offset):
        other = self.index + offset
        if not self.export and 0 <= other < len(self.paths):
            self.paths[self.index], self.paths[other] = self.paths[other], self.paths[self.index]
            self.index = other
            self.rebuild()

    def reverse(self):
        if self.paths and not self.export:
            self.paths.reverse()
            self.index = 0
            self.rebuild()

    def remove(self):
        if self.paths and not self.export:
            self.paths.pop(self.index)
            self.rebuild()

    def clear(self, reset=False):
        if self.export or (self.paths and not messagebox.askyesno(
                '새 작업' if reset else '목록 비우기', '사진 목록을 비울까요? 원본은 유지됩니다.')):
            return
        self.paths.clear()
        if reset:
            self.pinned.set(False)
            self.fixed_size = None
            self.duration.set('200')
            self.limit.set('1080')
            self.repeat.set('무한 반복')
            self.bg.set('흰색')
        self.rebuild()

    def sequence(self, *, visual=False):
        try:
            duration = 200 if visual else int(self.duration.get())
            limit = int(self.limit.get())
        except ValueError:
            raise ValueError('시간과 최대 변에 정수를 입력하세요.') from None
        return Sequence(tuple(self.paths), duration, limit, 'white' if self.bg.get() == '흰색'
                        else 'black', self.repeat.get() == '무한 반복', self.fixed_size)

    def timing(self, *_):
        if not self.frames:
            return
        try:
            seq = self.sequence()
        except ValueError as exc:
            self.pause()
            self.save_btn.state(['disabled'])
            self.play.state(['disabled'])
            self.status.configure(text=str(exc))
            return
        count = len(self.frames)
        if count < 2:
            self.status.configure(text='사진을 한 장 더 추가하세요.')
            return
        self.play.state(['!disabled'])
        self.save_btn.state(['!disabled'])
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = self.after(seq.duration, self.advance)
        w, h = self.preview_size
        self.status.configure(text=f'{count}장 · {w}×{h}px · {count*seq.duration/1000:g}초/회 · '
                                   f'{self.repeat.get()} · {self.bg.get()} 배경')

    def refresh(self, *_):
        self.stamps = None
        self.preview_size = None
        self.sync_size()
        self.pause()
        if self.pending:
            self.after_cancel(self.pending)
            self.pending = None
        if self.future:
            self.future.cancel()
            self.future = None
        self.stop.set()
        self.frames = []
        self.display = self.index
        self.photo = None
        self.draw()
        self.save_btn.state(['disabled'])
        self.play.state(['disabled'])
        if self.paths:
            self.status.configure(text='미리보기 준비 중…')
            self.pending = self.after(130, self.prepare)
        else:
            self.cache = PreviewCache()
            self.status.configure(text='사진을 두 장 이상 추가하세요.')

    def prepare(self):
        self.pending = None
        try:
            self.stop = Event()
            self.future = self.pool.submit(self.cache.prepare, self.sequence(visual=True), self.stop)
        except ValueError as exc:
            self.status.configure(text=str(exc))

    def poll(self):
        if self.incoming and self.incoming[0].done():
            self.finish_transfer()
        if self.future and self.future.done():
            future, self.future = self.future, None
            try:
                self.preview_size, self.frames, self.stamps = future.result()
                self.sync_size()
                self.draw()
                self.timing()
            except Exception as exc:
                self.status.configure(text=f'미리보기 오류 · {exc}')
        if self.export and self.export.done():
            future, self.export = self.export, None
            self.set_busy(False)
            try:
                path = future.result()
            except SourceChanged as exc:
                self.refresh()
                messagebox.showwarning('원본 다시 확인', str(exc))
            except Exception as exc:
                self.status.configure(text='저장 실패')
                messagebox.showerror('저장 실패', str(exc))
            else:
                self.status.configure(text=f'저장 완료 · {path}')
                messagebox.showinfo('GIF 저장 완료', str(path))

    def draw(self):
        self.canvas.delete('all')
        self.counter.configure(text='')
        if self.frames:
            self.counter.configure(text=f'{self.display+1} / {len(self.frames)}')
            w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
            frame = self.frames[self.display].copy()
            frame.thumbnail((max(1, w), max(1, h)))
            self.photo = ImageTk.PhotoImage(frame)
            self.canvas.create_image(w/2, h/2, image=self.photo)

    def pause(self):
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        self.play.configure(text='재생')

    def toggle(self):
        if self.timer:
            self.pause()
        elif self.frames:
            if self.display == len(self.frames)-1:
                self.display = 0
            self.play.configure(text='일시정지')
            self.tick()

    def tick(self):
        self.draw()
        self.timer = self.after(self.sequence().duration, self.advance)

    def advance(self):
        self.timer = None
        if self.display+1 == len(self.frames) and not self.sequence().infinite:
            self.pause()
            return
        self.display = (self.display+1) % len(self.frames)
        self.tick()

    def set_busy(self, busy):
        self.lock(busy)
        for widget in self.controls + self.inputs + [self.save_btn]:
            widget.state(['disabled' if busy else '!disabled'])
        self.sync_size()

    def save(self):
        if len(self.paths) < 2 or not self.frames or self.export or self.save_btn.instate(['disabled']):
            return
        self.pause()
        path = filedialog.asksaveasfilename(initialfile='photos.gif', defaultextension='.gif',
                                             filetypes=[('GIF', '*.gif')], confirmoverwrite=False)
        if not path:
            return
        try:
            path = single_destination(self.paths[0], path)
            overwrite = path.exists()
            if overwrite and not messagebox.askyesno('덮어쓰기 확인', f'{path}\n기존 파일을 교체할까요?'):
                return
            self.export = self.pool.submit(self.sequence().save, path, overwrite, expected=self.stamps)
            self.set_busy(True)
            self.status.configure(text='GIF 저장 중…')
        except (ValueError, OSError) as exc:
            messagebox.showerror('저장 오류', str(exc))

    def shutdown(self):
        for handle in (self.pending, self.timer):
            if handle:
                self.after_cancel(handle)
        self.pending = self.timer = None
        self.stop.set()
        self.future = None
        self.pool.shutdown(wait=False, cancel_futures=True)
