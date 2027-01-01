"""Standalone ordered-photo workspace. Only the Tk thread touches widgets."""
from collections import Counter, defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import ImageTk
from gif_grid import load_image, output_size, single_destination
from sequence import Sequence, SourceChanged, source_stamp, verify_sources
from worklist import folder_images


def photo_labels(paths):
    """Disambiguate names with the shortest distinct suffix of each folder."""
    folders = defaultdict(set)
    for path in paths:
        folders[path.name.casefold()].add(path.parent)
    suffixes = {}
    for name, parents in folders.items():
        if len(parents) < 2:
            continue
        counts = Counter(p.parts[-i:] for p in parents for i in range(1, len(p.parts)+1))
        for parent in parents:
            for depth in range(1, len(parent.parts)+1):
                suffix = parent.parts[-depth:]
                if counts[suffix] == 1:
                    break
            suffixes[name, parent] = Path(*suffix) if parent.parts else parent
    return [f'{p.name}  ·  {suffixes[p.name.casefold(), p.parent]}'
            if (p.name.casefold(), p.parent) in suffixes else p.name for p in paths]


class PreviewCache:
    """Used only by the serial worker. Retain one canvas and the active files."""

    def __init__(self):
        self.tiles = {}
        self.geometry = None

    def prepare(self, seq, stop):
        stamps = []
        by_path = {}
        for path in seq.paths:
            if stop.is_set():
                return
            if path not in by_path:
                by_path[path] = source_stamp(path)
            stamps.append(by_path[path])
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
        self.history = deque(maxlen=30)
        self.drag = None
        self.marker = None
        self.icons = {}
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
        ttk.Label(self, text='Ctrl 또는 Shift로 여러 장 선택  ·  드래그 또는 Ctrl+↑↓로 이동  ·  Ctrl+Z로 실행 취소',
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
        self.button(actions, '이름순', self.sort_names)
        self.undo_btn = self.button(actions, '실행 취소', self.undo)
        self.undo_btn.state(['disabled'])
        self.row_height = max(46, round(self.winfo_fpixels('1i') * .45))
        ttk.Style(self).configure('Photos.Treeview', rowheight=self.row_height, indent=0)
        self.tree = ttk.Treeview(left, show='tree headings', columns=('n', 'file'),
                                 style='Photos.Treeview', selectmode='extended', height=3)
        for col, title, width in [('#0', '사진', self.row_height+8), ('n', '순서', 60),
                                  ('file', '파일명', 240)]:
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, stretch=col == 'file', anchor='w' if col == 'file' else 'center')
        self.scroll = ttk.Scrollbar(left, command=self.tree.yview)
        self.scroll.pack(side='right', fill='y')
        self.tree.configure(yscrollcommand=self.scrolled)
        self.tree.pack(fill='both', expand=True)
        self.drop_line = tk.Frame(self.tree, bg='#52d9ff', height=3)
        self.tree.bind('<<TreeviewSelect>>', self.select)
        self.tree.bind('<Delete>', lambda e: self.remove() if not e.state & 5 else None)
        self.tree.bind('<ButtonPress-1>', self.press)
        self.tree.bind('<B1-Motion>', self.motion)
        self.tree.bind('<ButtonRelease-1>', self.release)
        self.tree.bind('<Escape>', self.cancel_drag)
        self.tree.bind('<Control-Up>', lambda e: self.move(-1) or 'break')
        self.tree.bind('<Control-Down>', lambda e: self.move(1) or 'break')
        self.tree.bind('<Control-z>', lambda e: self.undo() or 'break')
        self.tree.bind('<Control-a>', lambda e: self.select_all() or 'break')
        settings = ttk.LabelFrame(self, text='GIF 설정', padding=8)
        settings.pack(fill='x')
        self.inputs = []
        self.input_labels = []
        for i, (title, var, values) in enumerate([
                ('사진당 시간(ms)', self.duration, (20, 10000, 10)),
                ('반복', self.repeat, ('무한 반복', '한 번만')),
                ('최대 변(px)', self.limit, (0, 8192, 64)),
                ('배경', self.bg, ('흰색', '검정색'))]):
            row, col = divmod(i, 2)
            label = ttk.Label(settings, text=title)
            label.grid(row=row, column=col*2, sticky='w', pady=4)
            self.input_labels.append(label)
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
        self.stacked = None
        settings.bind('<Configure>', self.fit_settings)
        bar = ttk.Frame(self)
        bar.pack(side='bottom', fill='x', pady=(8, 0))
        self.play = self.button(bar, '재생', self.toggle)
        self.counter = ttk.Label(bar)
        self.counter.pack(side='right')
        self.canvas = tk.Canvas(self, width=1, height=1, bg='#202938', highlightthickness=0)
        self.canvas.pack(fill='both', expand=True, pady=(10, 0))
        self.canvas.bind('<Configure>', lambda e: self.draw())
        self.refresh()

    def fit_settings(self, event):
        # Compute the width of the two-column layout even while stacked.
        widths = [w.winfo_reqwidth() for w in self.input_labels]
        fields = [w.winfo_reqwidth() for w in self.inputs]
        wide = sum(max(widths[i::2]) + max(fields[i::2]) + 18 for i in range(2)) + 24
        stacked = event.width < wide
        if self.stacked == stacked:
            return
        self.stacked = stacked
        for i, (label, field) in enumerate(zip(self.input_labels, self.inputs)):
            row, col = (i, 0) if stacked else divmod(i, 2)
            label.grid_configure(row=row, column=2*col)
            field.grid_configure(row=row, column=2*col+1, padx=(4, 0) if stacked else (6, 12))
        self.pin.grid_configure(row=4 if stacked else 2)
        self.size_note.grid_configure(row=5 if stacked else 2, column=0 if stacked else 2)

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
        self.remember()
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

    def selected(self):
        return tuple(map(int, self.tree.selection()))

    def remember(self):
        self.history.append((tuple(self.paths), self.selected(), self.index))
        self.undo_btn.state(['!disabled'])

    def undo(self):
        if self.export or not self.history:
            return
        paths, selected, self.index = self.history.pop()
        self.paths = list(paths)
        self.rebuild(selected)

    def add(self, files):
        if not files or self.export:
            return
        self.remember()
        chosen = self.selected()
        self.paths.extend(Path(p) for p in files)
        self.rebuild(chosen or (0,))

    def rebuild(self, selected=None):
        self.cancel_drag()
        self.marker = None
        self.tree.delete(*self.tree.get_children())
        self.icons.clear()
        for i, label in enumerate(photo_labels(self.paths)):
            self.tree.insert('', 'end', iid=str(i), values=(i+1, label))
        self.index = min(self.index, max(0, len(self.paths)-1))
        if self.paths:
            self.tree.selection_set([str(i) for i in selected] if selected is not None else [str(self.index)])
            self.tree.focus(str(self.index))
            self.tree.see(str(self.index))
        self.undo_btn.state(['!disabled' if self.history else 'disabled'])
        if self.winfo_ismapped():
            self.tree.focus_set()
        self.refresh()

    def scrolled(self, start, end):
        self.scroll.set(start, end)
        self.show_icons(float(start), float(end))

    def show_icons(self, start=None, end=None):
        if not self.frames:
            return
        if start is None:
            start, end = self.tree.yview()
        n = len(self.frames)
        visible = range(max(0, int(start*n)-1), min(n, int(end*n)+2))
        for i in list(self.icons):
            if i not in visible:
                self.tree.item(str(i), image='')
                del self.icons[i]
        side = self.row_height-6
        for i in visible:
            if i not in self.icons:
                tile = self.frames[i].copy()
                tile.thumbnail((side, side))
                self.icons[i] = ImageTk.PhotoImage(tile, master=self.tree)
                self.tree.item(str(i), image=self.icons[i])

    def select_all(self):
        if self.paths:
            self.tree.selection_set(self.tree.get_children())

    def select(self, event):
        chosen = self.selected()
        if chosen:
            focus = self.tree.focus()
            self.index = int(focus) if focus and int(focus) in chosen else chosen[0]
            if not self.timer:
                self.display = self.index
        self.draw()

    def reorder(self, order, *, first=False):
        if self.export or order == list(range(len(self.paths))):
            return
        self.remember()
        chosen = set(self.selected())
        self.paths = [self.paths[i] for i in order]
        self.index = 0 if first else order.index(self.index)
        self.rebuild(None if first else [j for j, i in enumerate(order) if i in chosen])

    def move(self, offset):
        chosen = set(self.selected())
        order = list(range(len(self.paths)))
        for i in sorted(chosen, reverse=offset > 0):
            j = i + offset
            if 0 <= j < len(order) and order[j] not in chosen:
                order[i], order[j] = order[j], order[i]
        self.reorder(order)

    def reverse(self):
        self.reorder(list(reversed(range(len(self.paths)))), first=True)

    def sort_names(self):
        self.reorder(sorted(range(len(self.paths)), key=lambda i: self.paths[i].name.casefold()))

    def remove(self):
        chosen = set(self.selected())
        if self.export or not chosen:
            return
        self.remember()
        self.paths = [p for i, p in enumerate(self.paths) if i not in chosen]
        self.index = min(chosen)
        self.rebuild()

    def press(self, event):
        self.cancel_drag()
        row = self.tree.identify_row(event.y)
        if (self.export or not row or event.state & 5
                or self.tree.identify_region(event.x, event.y) not in ('cell', 'tree')):
            return
        self.tree.focus_set()
        self.tree.focus(row)
        if row not in self.tree.selection():
            self.tree.selection_set(row)
        self.drag = (row, event.y, None)
        return 'break'

    def cancel_drag(self, event=None):
        self.drag = None
        self.drop_line.place_forget()

    def motion(self, event):
        if not self.drag:
            return
        row, start, slot = self.drag
        if slot is None and abs(start-event.y) < 5:
            return 'break'
        height = self.tree.winfo_height()
        if event.y < self.row_height or event.y > height-16:
            self.tree.yview_scroll(-1 if event.y < self.row_height else 1, 'units')
        target = self.tree.identify_row(max(self.row_height, min(height-4, event.y)))
        if not target:
            target = str(len(self.paths)-1)
        box = self.tree.bbox(target)
        if box:
            after = event.y >= box[1]+box[3]/2
            self.drag = row, start, int(target)+after
            self.drop_line.place(x=0, y=box[1]+after*box[3]-2, relwidth=1)
        return 'break'

    def release(self, event):
        if not self.drag:
            return
        row, _, slot = self.drag
        self.cancel_drag()
        if slot is None:
            self.tree.selection_set(row)
        else:
            chosen = self.selected()
            selected = set(chosen)
            rest = [i for i in range(len(self.paths)) if i not in selected]
            at = slot - sum(i < slot for i in chosen)
            rest[at:at] = chosen
            self.reorder(rest)
        return 'break'

    def clear(self, reset=False):
        if self.export or (self.paths and not messagebox.askyesno(
                '새 작업' if reset else '목록 비우기', '사진 목록을 비울까요? 원본은 유지됩니다.')):
            return
        self.history.clear()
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
        for i in self.icons:
            self.tree.item(str(i), image='')
        self.icons.clear()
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
                self.show_icons()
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
        if self.marker is not None:
            self.tree.set(str(self.marker), 'n', self.marker+1)
        self.marker = None
        self.counter.configure(text='')
        if self.frames:
            self.marker = self.display
            self.tree.set(str(self.display), 'n', f'▶ {self.display+1}')
            self.counter.configure(text=f'선택 {len(self.tree.selection())}장   ·   화면 {self.display+1} / {len(self.frames)}')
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
        if not self.history:
            self.undo_btn.state(['disabled'])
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
