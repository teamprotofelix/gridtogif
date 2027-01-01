"""Independent thumbnail workspace. All Tk updates run on the main thread."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import ImageTk
from worklist import file_stamp
from recovery import CHANGED
from thumbnails import Result, Thumbnail, export_thumbnails, folder_sources


class ThumbnailPanel(ttk.Frame):
    def __init__(self, parent, lock, open_folder):
        super().__init__(parent, padding=16)
        self.lock = lock

        self.paths = []
        self.results = {}
        self.stamps = {}
        self.batch_settings = None
        self.active = ()
        self.folder = self.export = self.preview = self.pending = None
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.events = SimpleQueue()
        self.stop = Event()
        self.limit = tk.StringVar(self, '320')
        self.format = tk.StringVar(self, 'PNG')
        self.controls = []

        top = ttk.Frame(self)
        top.pack(fill='x')
        for text, action in [('새 작업', lambda: self.clear(True)), ('이미지 추가', self.choose),
                             ('폴더 추가', self.add_folder), ('선택 제외', self.remove),
                             ('목록 비우기', self.clear)]:
            btn = ttk.Button(top, text=text, command=action, width=-1)
            btn.pack(side='left', padx=(0, 6))
            self.controls.append(btn)
        ttk.Label(self, text='한 폴더에 원본명_thumbnail로 저장합니다. 행을 두 번 클릭하거나 Enter를 눌러 저장 경로와 실패 이유를 확인하세요.',
                  style='Muted.TLabel').pack(anchor='w', pady=10)
        footer = ttk.Frame(self)
        footer.pack(side='bottom', fill='x', pady=(12, 0))
        self.save_btn = ttk.Button(footer, style='Primary.TButton', command=self.save)
        self.save_btn.pack(side='right')
        self.stop_btn = ttk.Button(footer, text='중지', command=self.request_stop, width=-1)
        self.folder_btn = ttk.Button(footer, text='결과 폴더 열기', command=lambda: open_folder(self.folder))
        self.status = ttk.Label(footer, width=1)
        self.status.pack(side='left', fill='x', expand=True)
        self.bar = ttk.Progressbar(self)
        self.bar.pack(side='bottom', fill='x', pady=(10, 0))
        self.recovery = ttk.Frame(self)
        self.resume_btn = ttk.Button(self.recovery, command=lambda: self.save('미처리'))
        self.retry_btn = ttk.Button(self.recovery, command=lambda: self.save('실패'))
        self.recovery_hint = ttk.Label(self.recovery, style='Muted.TLabel')
        self.recovery_hint.pack(side='right')
        self.detail = ttk.Label(self, width=1, style='Muted.TLabel')
        self.detail.pack(side='bottom', fill='x', pady=(6, 0))

        options = ttk.LabelFrame(self, text='썸네일 설정', padding=10)
        options.pack(side='right', fill='y', padx=(14, 0))
        ttk.Label(options, text='긴 변 (px)').grid(row=0, column=0, sticky='w')
        length = ttk.Spinbox(options, textvariable=self.limit, from_=1, to=4096, increment=32, width=10)
        length.grid(row=0, column=1, sticky='e')
        ttk.Label(options, text='파일 형식').grid(row=1, column=0, sticky='w', pady=8)
        fmt = ttk.Combobox(options, textvariable=self.format, state='readonly', values=('PNG', 'JPG'), width=10)
        fmt.grid(row=1, column=1, sticky='e')
        self.controls.extend([length, fmt])
        self.hint = ttk.Label(options, style='Muted.TLabel')
        self.hint.grid(row=2, column=0, columnspan=2, sticky='w')
        self.canvas = tk.Canvas(options, width=300, height=100, bg='#202938', highlightthickness=0)
        self.canvas.grid(row=3, column=0, columnspan=2, sticky='nsew', pady=10)
        options.rowconfigure(3, weight=1)
        self.dimensions = ttk.Label(options, anchor='center')
        self.dimensions.grid(row=4, column=0, columnspan=2)
        self.canvas.bind('<Configure>', lambda _: self.draw())
        self.tile = self.photo = None

        listing = ttk.Frame(self)
        listing.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(listing, columns=('name', 'state', 'output'), show='headings', height=4)
        for col, title, width in [('name', '원본 이미지', 160), ('state', '상태', 74), ('output', '저장 파일 / 실패 이유', 200)]:
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, stretch=col != 'state')
        scroll = ttk.Scrollbar(listing, command=self.tree.yview)
        scroll.pack(side='right', fill='y')
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(fill='both', expand=True)
        self.tree.bind('<<TreeviewSelect>>', self.refresh)
        self.tree.bind('<Double-1>', self.show_result)
        self.tree.bind('<Return>', self.show_result)
        self.tree.bind('<Delete>', lambda e: self.remove() if not e.state & 5 else None)
        self.limit.trace_add('write', self.refresh)
        self.format.trace_add('write', self.refresh)
        self.rebuild()

    def choose(self):
        self.add(filedialog.askopenfilenames(filetypes=[('이미지', '*.png *.jpg *.jpeg *.webp *.bmp')]))

    def add_folder(self):
        folder = filedialog.askdirectory(title='원본 이미지 폴더 선택')
        if folder:
            try:
                files = folder_sources(folder)
                if files:
                    self.add(files)
                else:
                    self.status.configure(text='추가할 원본이 없습니다. 기존 썸네일은 제외합니다.')
            except OSError as exc:
                messagebox.showerror('폴더 읽기 실패', str(exc))

    def add(self, files):
        if self.export or not files:
            return
        before = len(self.paths)
        self.paths = list(dict.fromkeys(self.paths + [Path(p).absolute() for p in files]))
        if len(self.paths) > before:
            self.stamps.update((p, file_stamp(p)) for p in self.paths[before:])
            self.rebuild(before)
        else:
            self.status.configure(text='이미 목록에 있는 파일입니다.')

    def remove(self):
        selected = set(map(int, self.tree.selection()))
        if selected and not self.export:
            for i in selected:
                self.results.pop(self.paths[i], None)
                self.stamps.pop(self.paths[i], None)
            self.paths = [p for i, p in enumerate(self.paths) if i not in selected]
            self.rebuild(min(selected))

    def clear(self, reset=False):
        if self.export or (self.paths and not messagebox.askyesno(
                '새 작업' if reset else '목록 비우기', '썸네일 목록을 비울까요? 원본과 저장 결과는 유지됩니다.')):
            return
        self.paths.clear()
        self.results.clear()
        self.stamps.clear()
        self.batch_settings = None
        self.folder = None
        self.folder_btn.pack_forget()
        if reset:
            self.limit.set('320')
            self.format.set('PNG')
        self.rebuild()

    def settings(self):
        try:
            limit = int(self.limit.get())
        except ValueError:
            raise ValueError('긴 변은 1~4096px의 정수로 입력하세요.') from None
        return Thumbnail(limit, self.format.get())

    def rebuild(self, index=0):
        self.tree.delete(*self.tree.get_children())
        for i, path in enumerate(self.paths):
            self.tree.insert('', 'end', iid=str(i), values=(path.name, '대기', ''))
            if path in self.results:
                self.render_result(i)
        self.update_recovery()
        if self.paths:
            key = str(min(index, len(self.paths)-1))
            self.tree.selection_set(key)
            self.tree.focus(key)
            self.tree.see(key)
        self.status.configure(text=f'목록 {len(self.paths)}장' if self.paths else '이미지나 폴더를 추가하세요.')
        self.bar.configure(value=0)
        self.refresh()

    def render_result(self, i):
        path = self.paths[i]
        result = self.results[path]
        text = result.output.name if result.output else result.note
        self.tree.item(str(i), values=(path.name, result.state, text))

    def describe(self, path):
        result = self.results.get(path)
        if not result:
            return str(path)
        target = result.output or result.folder
        return f'원본  {path}\n{result.state}  {result.note}\n저장  {target}'

    def show_result(self, event):
        key = self.tree.identify_row(event.y) if event.num == 1 else self.tree.focus()
        if key and self.tree.exists(key):
            messagebox.showinfo('썸네일 작업 상세', self.describe(self.paths[int(key)]), parent=self)
        return 'break'

    def update_recovery(self):
        self.recovery.pack_forget()
        available = False
        for button, state, label in ((self.resume_btn, '미처리', '이어서 저장'),
                                     (self.retry_btn, '실패', '실패만 재시도…')):
            button.pack_forget()
            count = sum(result.state == state for result in self.results.values())
            if count and not self.export:
                available = True
                button.configure(text=f'{state} {count}장 · {label}')
                button.pack(side='left', padx=(0, 6))
        if available:
            settings = self.batch_settings
            self.recovery_hint.configure(text=f'이전 설정 · {settings.limit}px · {settings.format}')
            self.recovery.pack(side='bottom', fill='x', before=self.detail, pady=(6, 0))

    def refresh(self, *_):
        if self.pending:
            self.after_cancel(self.pending)
            self.pending = None
        if self.preview:
            self.preview.cancel()
            self.preview = None
        self.tile = None
        self.draw()
        self.detail.configure(text='')
        self.dimensions.configure(text='')
        self.hint.configure(text='PNG · 투명도 유지' if self.format.get() == 'PNG' else 'JPG · 흰색 배경 · 품질 90')
        self.save_btn.configure(text=f'전체 {len(self.paths)}장 저장…', state='disabled')
        selection = self.tree.selection()
        if self.paths and selection:
            source = self.paths[int(selection[0])]
            result = self.results.get(source)
            if result and result.output:
                detail = f'{result.note}px · {result.output}'
            elif result and result.note:
                detail = result.note
            else:
                detail = str(source)
            self.detail.configure(text=detail)
        try:
            settings = self.settings()
        except ValueError as exc:
            self.dimensions.configure(text=str(exc))
            return
        if self.paths and not self.export:
            self.save_btn.state(['!disabled'])
            if selection:
                self.pending = self.after(100, self.prepare, source, settings)

    def prepare(self, source, settings):
        self.pending = None
        self.preview = self.pool.submit(settings.render, source, preview=True)

    def draw(self):
        self.canvas.delete('all')
        self.photo = None
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        if not self.paths:
            self.canvas.create_text(w/2, h/2, text='이미지를 추가하면 여기에 표시됩니다.', fill='#b1c3d5')
        if self.tile:
            image = self.tile.copy()
            image.thumbnail((max(w, 1), max(h, 1)))
            self.photo = ImageTk.PhotoImage(image, master=self.canvas)
            self.canvas.create_image(w/2, h/2, image=self.photo)

    def request_stop(self):
        self.stop.set()
        self.stop_btn.configure(text='중지 중…', state='disabled')

    def save(self, state=None):
        if self.export or not self.paths:
            return
        if state is None:
            if self.save_btn.instate(['disabled']):
                return
            settings = self.settings()
            indices = tuple(range(len(self.paths)))
            folder = self.folder or self.paths[0].parent
        else:
            indices = tuple(i for i, path in enumerate(self.paths)
                            if path in self.results and self.results[path].state == state)
            if state == '미처리':
                for i in indices:
                    source = self.paths[i]
                    if self.stamps.get(source) is None or file_stamp(source) != self.stamps[source]:
                        self.results[source] = Result('확인 필요', self.results[source].folder, note=CHANGED)
                        self.render_result(i)
                indices = tuple(i for i in indices if self.results[self.paths[i]].state == state)
                self.update_recovery()
            if not indices:
                return
            settings = self.batch_settings
            folder = self.results[self.paths[indices[0]]].folder

        # Failed writes may need another destination. A stopped retry can
        # also leave unfinished items from more than one destination.
        if (state != '미처리' or not folder.is_dir()
                or any(self.results[self.paths[i]].folder != folder for i in indices)):
            chosen = filedialog.askdirectory(title='썸네일을 모을 폴더 선택',
                                             initialdir=folder if folder.is_dir() else self.paths[0].parent)
            if not chosen:
                return
            folder = Path(chosen)
        paths = tuple(self.paths[i] for i in indices)
        self.stamps.update((p, file_stamp(p)) for p in paths)
        self.stop.clear()
        try:
            self.export = self.pool.submit(export_thumbnails, settings, paths,
                                           folder, self.stop, self.events)
        except RuntimeError as exc:
            messagebox.showerror('썸네일 저장 실패', str(exc))
            return
        self.active = indices
        self.batch_settings = settings
        self.folder = folder
        self.done = self.failed = 0
        for i in indices:
            self.results[self.paths[i]] = Result('대기', folder)
            self.render_result(i)
        self.lock(True)
        for widget in self.controls:
            widget.state(['disabled'])
        self.update_recovery()
        self.refresh()
        self.folder_btn.pack_forget()
        self.stop_btn.configure(text='중지', state='normal')
        self.stop_btn.pack(side='right', before=self.save_btn, padx=6)
        self.status.configure(text='썸네일 저장 중…')
        self.bar.configure(maximum=len(indices), value=0)

    def poll(self):
        if self.preview and self.preview.done():
            future, self.preview = self.preview, None
            try:
                self.tile, original, size = future.result()
            except Exception as exc:
                self.dimensions.configure(text='읽기 실패 · 원본을 확인하세요.')
                if not self.tree.selection() or self.paths[int(self.tree.selection()[0])] not in self.results:
                    self.detail.configure(text=str(exc))
            else:
                self.dimensions.configure(text='%d×%d → %d×%dpx' % (*original, *size))
                self.draw()
        if not self.export:
            return
        finished = self.export.done()
        for _ in range(100):
            try:
                i, dest, note = self.events.get_nowait()
            except Empty:
                break
            row = self.active[i]
            self.results[self.paths[row]] = Result('완료' if dest else '실패', self.folder, dest, note)
            self.render_result(row)
            self.failed += int(dest is None)
            self.done += 1
        total = len(self.active)
        self.bar.configure(value=self.done)
        self.status.configure(text=f'처리 {self.done}/{total}장 · 실패 {self.failed}')
        if finished and self.events.empty():
            future, self.export = self.export, None
            for row in self.active[self.done:]:
                self.results[self.paths[row]] = Result('미처리', self.folder)
                self.render_result(row)
            self.active = ()
            self.update_recovery()
            self.lock(False)
            for widget in self.controls:
                widget.state(['!disabled'])
            self.stop_btn.pack_forget()
            self.folder_btn.pack(side='right', before=self.save_btn, padx=6)
            self.status.configure(text=f'성공 {self.done-self.failed} · 실패 {self.failed} · 미처리 {total-self.done}')
            self.refresh()
            if future.exception():
                messagebox.showerror('썸네일 저장 중단', str(future.exception()))

    def shutdown(self):
        if self.pending:
            self.after_cancel(self.pending)
        self.stop.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
