"""Standalone ordered-photo workspace. Only the Tk thread touches widgets."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import ImageTk
from gif_grid import output_size, single_destination
from sequence import Sequence
from worklist import folder_images


def preview(seq, stop):
    size = seq.size()
    # Bound the thumbnail cache independently of the output pixel budget.
    bound = min(480, int((12_000_000 / len(seq.paths)) ** .5))
    frames = []
    for path in seq.paths:
        if stop.is_set():
            return
        frames.append(seq.frame(path, output_size(size, bound)))
    return size, frames


class SequencePanel(ttk.Frame):
    def __init__(self, parent, lock):
        super().__init__(parent, padding=16)
        self.lock = lock
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.future = self.export = self.timer = self.pending = None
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
                           ('목록 비우기', self.clear)]:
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
            self.inputs.append(field)
            var.trace_add('write', self.refresh)
        ttk.Label(settings, text='최대 변 0은 첫 사진 크기 유지', style='Muted.TLabel').grid(
            row=2, column=0, columnspan=4, sticky='w')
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
            self.duration.set('200')
            self.limit.set('1080')
            self.repeat.set('무한 반복')
            self.bg.set('흰색')
        self.rebuild()

    def sequence(self):
        try:
            duration, limit = int(self.duration.get()), int(self.limit.get())
        except ValueError:
            raise ValueError('시간과 최대 변에 정수를 입력하세요.') from None
        return Sequence(tuple(self.paths), duration, limit, 'white' if self.bg.get() == '흰색'
                        else 'black', self.repeat.get() == '무한 반복')

    def refresh(self, *_):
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
            self.status.configure(text='사진을 두 장 이상 추가하세요.')

    def prepare(self):
        self.pending = None
        try:
            self.stop = Event()
            self.future = self.pool.submit(preview, self.sequence(), self.stop)
        except ValueError as exc:
            self.status.configure(text=str(exc))

    def poll(self):
        if self.future and self.future.done():
            future, self.future = self.future, None
            try:
                size, self.frames = future.result()
                self.draw()
                count = len(self.paths)
                if count >= 2:
                    self.play.state(['!disabled'])
                    self.save_btn.state(['!disabled'])
                self.status.configure(text=f'{count}장 · {size[0]}×{size[1]}px · '
                                      f'{count*self.sequence().duration/1000:g}초/회' if count >= 2
                                      else '사진을 한 장 더 추가하세요.')
            except Exception as exc:
                self.status.configure(text=f'미리보기 오류 · {exc}')
        if self.export and self.export.done():
            future, self.export = self.export, None
            self.set_busy(False)
            try:
                path = future.result()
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

    def save(self):
        if len(self.paths) < 2 or not self.frames or self.export:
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
            self.export = self.pool.submit(self.sequence().save, path, overwrite)
            self.set_busy(True)
            self.status.configure(text='GIF 저장 중…')
        except (ValueError, OSError) as exc:
            messagebox.showerror('저장 오류', str(exc))

    def shutdown(self):
        self.stop.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
