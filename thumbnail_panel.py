"""Independent thumbnail workspace. All Tk updates run on the main thread."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import ImageTk
from thumbnails import Thumbnail, export_thumbnails, folder_sources


class ThumbnailPanel(ttk.Frame):
    def __init__(self, parent, lock, open_folder):
        super().__init__(parent, padding=16)
        self.lock = lock

        self.paths = []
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
        ttk.Label(self, text='목록 전체를 한 폴더에 원본명_thumbnail로 저장합니다. 비율을 유지하고 작은 사진은 확대하지 않습니다.',
                  style='Muted.TLabel').pack(anchor='w', pady=10)
        footer = ttk.Frame(self)
        footer.pack(side='bottom', fill='x', pady=(12, 0))
        self.save_btn = ttk.Button(footer, style='Primary.TButton', command=self.save)
        self.save_btn.pack(side='right')
        self.stop_btn = ttk.Button(footer, text='중지', command=self.stop.set, width=-1)
        self.folder_btn = ttk.Button(footer, text='결과 폴더 열기', command=lambda: open_folder(self.folder))
        self.status = ttk.Label(footer, width=1)
        self.status.pack(side='left', fill='x', expand=True)
        self.bar = ttk.Progressbar(self)
        self.bar.pack(side='bottom', fill='x', pady=(10, 0))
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
        for col, title, width in [('name', '원본 이미지', 160), ('state', '상태', 74), ('output', '저장 파일', 200)]:
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, stretch=col != 'state')
        scroll = ttk.Scrollbar(listing, command=self.tree.yview)
        scroll.pack(side='right', fill='y')
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(fill='both', expand=True)
        self.tree.bind('<<TreeviewSelect>>', self.refresh)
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
            self.rebuild(before)
        else:
            self.status.configure(text='이미 목록에 있는 파일입니다.')

    def remove(self):
        selected = set(map(int, self.tree.selection()))
        if selected and not self.export:
            self.paths = [p for i, p in enumerate(self.paths) if i not in selected]
            self.rebuild(min(selected))

    def clear(self, reset=False):
        if self.export or (self.paths and not messagebox.askyesno(
                '새 작업' if reset else '목록 비우기', '썸네일 목록을 비울까요? 원본과 저장 결과는 유지됩니다.')):
            return
        self.paths.clear()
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
        self.errors = {}
        for i, path in enumerate(self.paths):
            self.tree.insert('', 'end', iid=str(i), values=(path.name, '대기', ''))
        if self.paths:
            key = str(min(index, len(self.paths)-1))
            self.tree.selection_set(key)
            self.tree.focus(key)
            self.tree.see(key)
        self.status.configure(text=f'목록 전체 {len(self.paths)}장 저장' if self.paths else '이미지나 폴더를 추가하세요.')
        self.bar.configure(value=0)
        self.refresh()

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
        self.save_btn.configure(text=f'썸네일 {len(self.paths)}장 저장…', state='disabled')
        try:
            settings = self.settings()
        except ValueError as exc:
            self.dimensions.configure(text=str(exc))
            return
        if self.paths and not self.export:
            self.save_btn.state(['!disabled'])
        if self.paths and self.tree.selection():
            i = int(self.tree.selection()[0])
            source = self.paths[i]
            self.detail.configure(text=f'{source}  {self.errors.get(i, "")}')
            if not self.export:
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

    def save(self):
        if self.export or self.save_btn.instate(['disabled']):
            return
        folder = filedialog.askdirectory(title='썸네일을 모을 폴더 선택', initialdir=self.folder or self.paths[0].parent)
        if not folder:
            return
        self.folder = Path(folder)
        self.errors.clear()
        self.stop.clear()
        self.done = 0
        for i in range(len(self.paths)):
            self.tree.set(str(i), 'state', '대기')
            self.tree.set(str(i), 'output', '')
        self.export = self.pool.submit(export_thumbnails, self.settings(), tuple(self.paths),
                                       self.folder, self.stop, self.events)
        self.lock(True)
        for widget in self.controls:
            widget.state(['disabled'])
        self.refresh()
        self.folder_btn.pack_forget()
        self.stop_btn.pack(side='right', before=self.save_btn, padx=6)
        self.status.configure(text='썸네일 저장 중…')
        self.bar.configure(maximum=len(self.paths), value=0)

    def poll(self):
        if self.preview and self.preview.done():
            future, self.preview = self.preview, None
            try:
                self.tile, original, size = future.result()
            except Exception as exc:
                self.dimensions.configure(text='읽기 실패 · 원본을 확인하세요.')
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
            if dest is None:
                self.errors[i] = note
            self.tree.set(str(i), 'state', '완료' if dest else '실패')
            self.tree.set(str(i), 'output', dest.name if dest else note)
            self.done += 1
        self.bar.configure(value=self.done)
        self.status.configure(text=f'처리 {self.done}/{len(self.paths)}장 · 실패 {len(self.errors)}')
        if finished and self.events.empty():
            future, self.export = self.export, None
            self.lock(False)
            for widget in self.controls:
                widget.state(['!disabled'])
            self.stop_btn.pack_forget()
            self.folder_btn.pack(side='right', before=self.save_btn, padx=6)
            self.status.configure(text=f'성공 {self.done-len(self.errors)} · 실패 {len(self.errors)} · 미처리 {len(self.paths)-self.done}')
            self.refresh()
            if future.exception():
                messagebox.showerror('썸네일 저장 중단', str(future.exception()))

    def shutdown(self):
        if self.pending:
            self.after_cancel(self.pending)
        self.stop.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
