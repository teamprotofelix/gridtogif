"""Grid to GIF – standalone Tkinter desktop app."""
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from PIL import Image, ImageTk
from gif_grid import Collage, MeasuredGrid, grid_layout, load_image, save_gif, single_destination
from collage_editor import CollageEditor
from sequence_panel import SequencePanel
from thumbnail_panel import ThumbnailPanel
from guides import (Assessment, Confidence, assess_collage, assess_grid, assess_unified,
                    boundary_points, differing_edges, suggest, viewport)
from preview import PreviewWorker, Request, ReviewChanged, source_identity
from batch import (Job, Settings, Update, apply_update, changed_review, explain_failure, pixel_digest, process,
                   recovery_jobs, review_note, run_jobs, snapshot, targets)
import recovery
from worklist import file_stamp, GridOverride, WorkList, folder_images
from review_files import SUFFIX, match_reviews, save_reviews
from presets import Preset, load_presets, preset_path, save_preset, validate_name

OUTPUTS = {'GIF': 'gif', '개별 사진': 'photos'}

BG = '#141a24'
PANEL = '#202938'
FG = '#e9eef7'
MUTED = '#aab9cc'
ACCENT = '#69c4f5'


DETECTION_NAMES = {None: '자동 판단', False: '일반 격자', True: '콜라주'}
DETECTION_MODES = {name: mode for mode, name in DETECTION_NAMES.items()}


class GridDialog(simpledialog.Dialog):
    def __init__(self, parent, item, common, image=None, *, more_reviews=False, sequence=None):
        self.item = item
        self.common = common
        self.review_job = item.job if item.state in ('보류', '확인 필요') else None
        self.review_digest = item.review_digest
        self.sequence = sequence
        self.skipped = False
        self.source_stamp = None
        self.differences = []
        self.candidate_label = 'A'
        self.zoom = 1
        self.more_reviews = more_reviews
        self.advance = False
        # A skipped job may have read newer pixels than the main preview.
        self.image = None if self.review_job else image
        self.restore = False
        self.point = 0
        self.origin = None
        self.analysis_job = None
        self.assessment = None
        super().__init__(parent, '이 파일만 조정')

    def body(self, master):
        self.configure(bg=BG)
        master.configure(bg=BG)
        active = self.item.effective(self.common)
        self.dimensions = (active.rows, active.cols) if self.item.override and self.item.override.rows else None
        self.measured = active.measured
        title = self.item.path.name
        if self.sequence:
            index, total = self.sequence
            title = f'연속 검토 {index}/{total} · {self.item.state} · {title}'
        ttk.Label(master, text=title, wraplength=620, foreground=ACCENT).pack(anchor='w', pady=5)
        grid = ttk.Frame(master)
        grid.pack(fill='x', pady=3)
        self.grid_label = ttk.Label(grid)
        self.grid_label.pack(side='left')
        self.show_dimensions()
        if self.image is not None or self.review_job:
            self.auto_btn = ttk.Button(grid, text='통합 인식', width=-1,
                                       command=lambda: self.analyze(auto=True, collage=None))
            self.auto_btn.pack(side='right')
            self.collage_btn = ttk.Button(grid, text='콜라주 인식', width=-1,
                                          command=lambda: self.analyze(auto=True, collage=True))
            self.collage_btn.pack(side='right', padx=4)
        controls = ttk.Frame(master)
        controls.pack(fill='x')
        self.inputs = []
        self.values = []
        for name, value in [('외곽 (px)', active.outer), ('격자 간격 (px)', active.gutter)]:
            ttk.Label(controls, text=name).pack(side='left')
            var = tk.StringVar(self, str(value))
            field = ttk.Spinbox(controls, textvariable=var, from_=0, to=2000, width=5)
            field.pack(side='left', padx=(5, 12))
            self.inputs.append(field)
            self.values.append(var)
        self.uniform_btn = ttk.Button(grid, text='균일값으로 전환', width=-1,
                                      command=self.use_uniform)
        if self.image is not None or self.review_job:
            self.build_view(master, controls)
        self.sync_measurement()
        text = f'공통값  {self.common.rows}행 × {self.common.cols}열 · 외곽 {self.common.outer}px · 간격 {self.common.gutter}px'
        ttk.Label(master, text=text, style='Muted.TLabel').pack(anchor='w', pady=4)
        return self.inputs[0]

    def build_view(self, master, controls):
        self.suggest_btn = ttk.Button(controls, text='추천값 미리보기', width=-1,
                                      command=self.analyze)
        self.suggest_btn.pack(side='right')
        self.edit_btn = ttk.Button(controls, text='영역 편집', width=-1, command=self.edit_boxes)
        self.edit_btn.pack(side='right', padx=4)
        verdict_row = ttk.Frame(master)
        verdict_row.pack(fill='x')
        self.compare_btn = ttk.Button(verdict_row, command=self.compare_candidate)
        self.verdict = ttk.Label(verdict_row, wraplength=510)
        self.verdict.pack(side='left')
        self.note = ttk.Label(master, style='Muted.TLabel', wraplength=650)
        self.note.pack(anchor='w', pady=5)
        self.note.configure(text='100% · 드래그로 이동 · 붉은 영역은 저장에서 제외됩니다.')
        self.canvas = tk.Canvas(master, bg=PANEL, highlightthickness=0, cursor='fleur',
                                width=min(760, self.winfo_screenwidth()-80),
                                height=max(140, min(380, self.winfo_screenheight()-400,
                                                    self.parent.winfo_height()-360)))
        self.canvas.pack(fill='both', expand=True)
        nav = ttk.Frame(master)
        nav.pack(fill='x', pady=(6, 0))
        for label, delta in [('이전 경계', -1), ('다음 경계', 1)]:
            ttk.Button(nav, text=label, width=-1,
                       command=lambda step=delta: self.move_point(step)).pack(side='left', padx=2)
        self.mask = tk.BooleanVar(self, True)
        ttk.Checkbutton(nav, text='잘림 표시', variable=self.mask,
                        command=self.redraw).pack(side='left', padx=6)
        self.diff_btn = ttk.Button(nav, width=-1, command=self.toggle_differences)
        self.position = ttk.Label(nav)
        self.position.pack(side='right')
        self.canvas.bind('<Configure>', self.redraw)
        self.canvas.bind('<ButtonPress-1>', self.begin_drag)
        self.canvas.bind('<B1-Motion>', self.drag)
        for var in self.values:
            var.trace_add('write', self.edit_draft)

    def edit_draft(self, *_):
        if self.assessment:
            if self.assessment.confidence is Confidence.REVIEW:
                # The inferred dimensions still need approval after a margin edit.
                self.verdict.configure(text='수동 조정 · 인식한 행·열을 확인하세요.', foreground='#ffd15f')
            else:
                self.assessment = None
                self.verdict.configure(text='수동 조정 · 자동 인식 평가가 해제되었습니다.', foreground=MUTED)
            self.note.configure(text='잘림 영역을 확인한 후 적용하세요.')
            if self.analysis_job is None:
                self.apply_btn.configure(state='normal')
        self.redraw()

    def compare_candidate(self):
        current = self.assessment
        if current and current.alternative and self.analysis_job is None:
            point, origin, zoom = self.point, self.origin, self.zoom
            self.candidate_label = self.other_label()
            self.set_collage(replace(current, grid=current.alternative, alternative=current.grid))
            self.point, self.origin, self.zoom = point, origin, zoom
            self.redraw()

    def other_label(self):
        return 'B' if self.candidate_label == 'A' else 'A'

    def toggle_differences(self):
        self.zoom = 1 if self.zoom > 1 else 3
        self.point = 0
        self.origin = None
        self.redraw()

    def clear_comparison(self):
        self.diff_btn.pack_forget()
        self.compare_btn.pack_forget()
        self.differences = []
        self.zoom = 1
        self.origin = None

    def show_assessment(self, result):
        self.assessment = result
        self.clear_comparison()
        if result.alternative:
            boxes, other = result.grid.boxes, result.alternative.boxes
            self.differences = differing_edges(boxes, other)
            self.compare_btn.configure(text=f'후보 {self.other_label()} 보기 · {len(other)}장')
            self.compare_btn.pack(side='right')
            if self.differences:
                self.diff_btn.pack(side='left')
                self.zoom = 3
                self.note.configure(text=f'후보 {self.candidate_label} · {len(boxes)}장   하늘색은 현재 경계, '
                                         '노란 점선은 다른 후보, 빨간색은 제외 영역입니다.')
        self.redraw()
        held = result.confidence is Confidence.HOLD
        self.apply_btn.configure(state='disabled' if held else 'normal')
        color = ACCENT if result.confidence is Confidence.HIGH else '#ffd15f'
        self.verdict.configure(text=result.message, foreground=color)
        self.edit_btn.configure(style='Primary.TButton' if held else 'TButton')
        if held:
            self.note.configure(text='사선이나 겹침이 있으면 영역 편집에서 겹치지 않는 직사각형을 직접 그리세요.')

    def sync_measurement(self):
        for field in self.inputs:
            field.configure(state='disabled' if self.measured else 'normal')
        if self.measured:
            self.uniform_btn.pack(side='right', padx=4)
            if self.image is not None:
                self.note.configure(text=self.measured.description())
        else:
            self.uniform_btn.pack_forget()
        if self.image is not None:
            self.suggest_btn.configure(state='disabled' if self.measured else 'normal')

    def use_uniform(self):
        if self.assessment and self.assessment.alternative:
            self.clear_comparison()
            self.assessment = Assessment(Confidence.REVIEW, '수동 경계를 확인하세요.')
        self.measured = None
        self.show_dimensions()
        self.sync_measurement()
        if self.image is not None:
            self.edit_draft()
            self.note.configure(text='모든 경계에 균일한 외곽과 간격을 적용합니다.')

    def show_dimensions(self):
        if isinstance(self.measured, Collage):
            self.grid_label.configure(text=f'콜라주 · {len(self.measured.boxes)}장')
            return
        rows, cols = self.dimensions or (self.common.rows, self.common.cols)
        scope = '개별' if self.dimensions else '공통'
        self.grid_label.configure(text=f'{scope} 배열 · {rows}행 × {cols}열 · {rows*cols}칸')

    def draft(self):
        values = GridOverride(*(int(var.get()) for var in self.values), *(self.dimensions or ()),
                              measured=self.measured)
        layout = None
        if self.image is not None:
            rows, cols = self.dimensions or (self.common.rows, self.common.cols)
            if self.measured:
                layout = self.measured.layout(self.image.size, rows, cols)
            else:
                layout = grid_layout(*self.image.size, rows, cols, values.outer, values.gutter)
        return values, layout

    def move_point(self, delta):
        self.point += delta
        self.origin = None
        self.redraw()

    def begin_drag(self, event):
        self.anchor = (event.x, event.y, self.origin)

    def drag(self, event):
        x, y, origin = self.anchor
        if origin:
            self.origin = (origin[0]+round((x-event.x)/self.zoom),
                           origin[1]+round((y-event.y)/self.zoom))
            self.redraw()

    def redraw(self, *_):
        cv = self.canvas
        cv.delete('all')
        if self.image is None:
            return
        try:
            _, layout = self.draft()
        except ValueError:
            self.position.configure(text='외곽과 간격을 확인하세요.')
            return
        zoom = self.zoom
        if zoom > 1:
            points = [((x+r)//2, (y+b)//2) for (x, y, r, b), _ in self.differences]
        else:
            points = boundary_points(layout)
        self.diff_btn.configure(text='100%로 보기' if zoom > 1 else '차이 확대')
        self.point %= len(points)
        width, height = cv.winfo_width(), cv.winfo_height()
        if min(width, height) < max(2, zoom):
            return
        label = '차이' if zoom > 1 else '경계'
        self.position.configure(text=f'{zoom*100}% · {label} {self.point+1}/{len(points)} · 영역 {len(layout.boxes)}개')
        if self.origin is None:
            cx, cy = points[self.point]
            self.origin = (cx-width//(2*zoom), cy-height//(2*zoom))
        x, y = self.origin
        w, h = min(width//zoom, self.image.width), min(height//zoom, self.image.height)
        x = max(0, min(x, self.image.width-w))
        y = max(0, min(y, self.image.height-h))
        self.origin = (x, y)
        tile = viewport(self.image, layout, (x, y, x+w, y+h), self.mask.get())
        if zoom > 1:
            tile = tile.resize((w*zoom, h*zoom), Image.Resampling.NEAREST)
        self.photo = ImageTk.PhotoImage(tile, master=self)
        left, top = (width-w*zoom)//2, (height-h*zoom)//2

        def screen(u, v):
            return left+(u-x)*zoom, top+(v-y)*zoom

        cv.create_image(left, top, image=self.photo, anchor='nw')
        if self.mask.get():
            for u, v, right, bottom in layout.boxes:
                cv.create_rectangle(*screen(u, v), *screen(right, bottom), outline='#60e5ff')
            for (u, v, right, bottom), side in self.differences:
                cv.create_line(*screen(u, v), *screen(right, bottom), width=2,
                               fill='#ffd15f' if side else '#60e5ff', dash=(5, 3) if side else (),
                               tags='difference')
            px, py = screen(*points[self.point])
            cv.create_oval(px-8, py-8, px+8, py+8, outline='#ffd15f', width=2)

    def edit_boxes(self):
        current = self.measured if isinstance(self.measured, Collage) else None
        if isinstance(self.measured, MeasuredGrid):
            grid = self.measured
            current = Collage(self.image.size, grid.layout(self.image.size, *grid.dimensions).boxes)
        result = CollageEditor(self, self.image, current).result
        if result is not None:
            self.set_collage(Assessment(Confidence.REVIEW,
                                         f'편집한 영역 {len(result.boxes)}개를 확인하세요.', result))

    def set_collage(self, assessment):
        self.point = 0
        self.origin = None
        self.dimensions = None
        self.measured = assessment.grid
        for var in self.values:
            var.set('0')
        self.show_dimensions()
        self.sync_measurement()
        self.show_assessment(assessment)

    def analyze(self, auto=False, collage=False, *, reload_source=False):
        if self.analysis_job is not None:
            return
        self.apply_btn.configure(state='disabled')
        self.uniform_btn.configure(state='disabled')
        self.auto_btn.configure(state='disabled')
        self.collage_btn.configure(state='disabled')
        self.clear_comparison()
        self.candidate_label = 'A'
        self.edit_btn.configure(state='disabled')
        self.suggest_btn.configure(state='disabled')
        if reload_source:
            for field in self.inputs:
                field.configure(state='disabled')
        self.note.configure(text='원본을 다시 읽고 있습니다…' if reload_source else '격자선 확인 중…')
        before = tuple(var.get() for var in self.values)
        results = queue.SimpleQueue()
        image = self.image
        rows, cols = self.dimensions or (self.common.rows, self.common.cols)

        source = self.item.path
        keep_override = reload_source and self.item.override is not None

        def worker():
            try:
                stamp = source_identity(source) if reload_source else None
                pixels = load_image(source) if reload_source else image
                digest = pixel_digest(pixels) if reload_source else None
                if keep_override:
                    candidate = None
                elif collage is None:
                    candidate = assess_unified(pixels)
                elif collage:
                    candidate = assess_collage(pixels)
                else:
                    candidate = assess_grid(pixels) if auto else suggest(pixels, rows, cols)
                results.put((pixels, candidate, digest, stamp, None))
            except Exception as exc:
                results.put((None, None, None, None, str(exc) or type(exc).__name__))

        def receive():
            try:
                pixels, candidate, digest, stamp, error = results.get_nowait()
            except queue.Empty:
                self.analysis_job = self.after(30, receive)
                return
            self.analysis_job = None
            if reload_source:
                if error:
                    self.note.configure(text=f'원본 검토 실패 · {error}')
                    return
                self.image = pixels
                self.review_digest = digest
                self.source_stamp = stamp
                self.redraw()
            held = self.assessment and self.assessment.confidence is Confidence.HOLD
            self.apply_btn.configure(state='disabled' if held else 'normal')
            self.auto_btn.configure(state='normal')
            self.collage_btn.configure(state='normal')
            self.edit_btn.configure(state='normal')
            self.uniform_btn.configure(state='normal')
            self.sync_measurement()
            if error:
                self.note.configure(text=f'분석 실패 · {error}')
            elif keep_override:
                if self.item.review_digest and self.item.review_digest != digest:
                    self.show_assessment(Assessment(Confidence.REVIEW,
                                                    '원본이 변경됐습니다. 기존 경계를 다시 확인하세요.'))
                else:
                    self.note.configure(text='기존 파일별 보정을 표시합니다. 필요하면 다시 인식하세요.')
            elif candidate is None:
                self.note.configure(text='일치하는 격자선이 부족합니다. 수동으로 조정하세요.')
            elif before != tuple(var.get() for var in self.values):
                self.note.configure(text='입력값이 바뀌어 추천을 취소했습니다.')
            else:
                if auto:
                    result = candidate
                    candidate = result.grid
                    if candidate is None:
                        self.show_assessment(result)
                        return
                    self.point = 0
                    self.origin = None
                    if isinstance(candidate, Collage):
                        self.set_collage(result)
                        return
                    self.dimensions = candidate.dimensions
                    margins = candidate.uniform()
                    self.measured = None if margins else candidate
                    self.show_dimensions()
                    if self.measured:
                        # Provide valid starting values if the user switches
                        # back to uniform controls after an automatic scan.
                        self.values[0].set(str(min(candidate.edges)))
                        self.values[1].set(str(min(candidate.gaps(candidate.xs)
                                                   + candidate.gaps(candidate.ys))))
                        self.sync_measurement()
                        self.show_assessment(result)
                        return
                    self.sync_measurement()
                    candidate = margins
                outer, gap = candidate
                self.values[0].set(str(outer))
                self.values[1].set(str(gap))
                if auto:
                    self.show_assessment(result)
                self.note.configure(text=f'추천 외곽 {outer}px · 간격 {gap}px — 확인 후 이 파일에 적용하세요.')

        threading.Thread(target=worker, name='grid-analysis', daemon=True).start()
        self.analysis_job = self.after(30, receive)

    def destroy(self):
        if self.analysis_job is not None:
            self.after_cancel(self.analysis_job)
        super().destroy()
        # Tk objects must be released here, not by cyclic GC in an export worker.
        self.values.clear()
        self.mask = self.advance_var = self.photo = None

    def buttonbox(self):
        row = ttk.Frame(self, padding=8)
        row.pack(fill='x')
        if not self.sequence:
            ttk.Button(row, text='공통값으로 복귀', command=self.reset,
                       state='normal' if self.item.override else 'disabled').pack(side='left')
        ttk.Button(row, text='검토 종료' if self.sequence else '취소',
                   width=-1, command=self.cancel).pack(side='right')
        if self.sequence:
            self.skip_btn = ttk.Button(row, text='건너뛰기', width=-1, command=self.skip)
            self.skip_btn.pack(side='left', padx=6)
        action = '적용 후 다음' if self.sequence else '이 파일에 적용'
        if self.sequence and self.sequence[0] == self.sequence[1]:
            action = '적용 후 종료'
        self.apply_btn = ttk.Button(row, text=action, width=-1, style='Primary.TButton',
                                    command=self.ok)
        self.apply_btn.pack(side='right', padx=6)
        self.bind('<Return>', self.ok)
        self.bind('<Escape>', self.cancel)
        if self.more_reviews:
            self.advance_var = tk.BooleanVar(self, False)
            ttk.Checkbutton(row, text='적용 후 다음 검토', variable=self.advance_var).pack(side='left', padx=8)
        if self.review_job:
            mode = DETECTION_NAMES[self.review_job.collage]
            self.title(f'{mode} 검토 · {self.item.path.name}')
            self.analyze(auto=True, collage=self.review_job.collage, reload_source=True)

    def skip(self):
        self.skipped = True
        self.cancel()

    def reset(self):
        self.restore = True
        self.cancel()

    def validate(self):
        if self.review_job and self.image is None:
            return False
        if self.analysis_job is not None or self.apply_btn.instate(['disabled']):
            return False
        try:
            values, layout = self.draft()
            if (self.dimensions or isinstance(self.measured, Collage)) and layout and self.common.limit > len(layout.boxes):
                messagebox.showerror('프레임 수 오류', '공통 프레임 수를 줄이거나 0으로 설정하세요.', parent=self)
                return False
            if self.assessment and self.assessment.confidence is Confidence.REVIEW:
                if not messagebox.askyesno('분할 확인', self.assessment.reason +
                                           '\n잘림 영역을 확인하셨나요? 이 파일에 적용할까요?',
                                           default='no', parent=self):
                    return False
            if self.source_stamp is not None:
                try:
                    unchanged = source_identity(self.item.path) == self.source_stamp
                except OSError:
                    unchanged = False
                if not unchanged:
                    self.apply_btn.configure(state='disabled')
                    messagebox.showwarning('원본 변경', '원본이 변경됐습니다. 검토 창을 다시 열어 주세요.', parent=self)
                    return False
            # A later common preset must not move a reviewed rectangle.
            if self.review_digest and not values.measured and values.rows is None:
                values = replace(values, rows=self.common.rows, cols=self.common.cols)
            self.result = values
            self.advance = self.more_reviews and self.advance_var.get()
        except ValueError:
            messagebox.showerror('보정 오류', '행·열에 맞게 외곽과 간격을 0~2000px로 입력하세요.', parent=self)
            return False
        return True


class App:
    def __init__(self, root, config_path=None):
        self.config_path = config_path or preset_path()
        self.record_path = Path(self.config_path).with_name('workspace.json')
        self.recording = tk.BooleanVar(root, False)
        self.root = root
        root.title('Grid to GIF | 이미지 분할 · GIF 제작')
        root.geometry('1120x760')
        root.minsize(850, 610)
        root.configure(bg=BG)
        self.image = self.path = None
        self.worker = PreviewWorker()
        self.visual_key = self.preview_identity = self.preview_digest = None
        self.preview_hint = self.preview_warning = ''
        self.source_checks = 0
        self.work = WorkList()
        self.current = None
        self.layout = None
        self.order = []
        self.preview_frames = []
        self.source_photo = self.animation_photo = None
        self.timer = self.refresh_job = None
        self.index = 0
        self.preview_duration = 200
        self.playing = True
        self.folder = None
        self.busy = False
        self.events = queue.Queue()
        self.defaults = dict(
            rows='3', cols='3', outer='0', gutter='0', duration='200', limit='0',
            output='GIF', photo_format='PNG', quality='95',
            max_side='0', direction='가로 우선', background='흰색', loop='무한 반복')
        self.vars = {k: tk.StringVar(value=v) for k,v in self.defaults.items()}
        self.reverse = tk.BooleanVar(value=False)
        self.pingpong = tk.BooleanVar(value=False)
        self.trim = tk.BooleanVar(value=True)
        self.configure_style()
        self.fields = {}
        self.last_pending = {}
        self.previous_checks = None
        self.build()
        self.split_mode.trace_add('write', self.schedule_refresh)
        self.detection.trace_add('write', self.schedule_refresh)
        for v in [*self.vars.values(), self.reverse, self.pingpong, self.trim]:
            v.trace_add('write', self.schedule_refresh)
        for key in ('output', 'photo_format'):
            self.vars[key].trace_add('write', self.sync_output)
        self.sync_output()
        for index in range(len(self.tabs)):
            self.root.bind(f'<Control-Key-{index+1}>',
                           lambda event, i=index: self.select_tab(i))
        self.root.bind('<Control-n>', lambda e: self.extra_panel.clear(True) if self.extra_panel else self.new_project())
        self.root.bind('<Control-s>', lambda e: self.extra_panel.save() if self.extra_panel else self.single_btn.invoke())
        self.root.bind('<Control-Shift-Delete>', lambda e: self.extra_panel.clear() if self.extra_panel else self.clear())
        self.tree.bind('<Delete>', lambda e: self.remove() if not e.state & 5 else None)
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.root.bind('<Destroy>', self.on_destroy, add=True)
        self.poll_job = self.root.after(20, self.poll)

    def configure_style(self):
        s = ttk.Style(self.root)
        s.theme_use('clam')
        s.configure('.', background=BG, foreground=FG, font=('Segoe UI', 10))
        s.configure('TFrame', background=BG)
        s.configure('TLabel', background=BG, foreground=FG)
        s.configure('Muted.TLabel', foreground=MUTED)
        s.configure('Title.TLabel', font=('Segoe UI', 21, 'bold'))
        s.configure('TLabelframe', background=BG, bordercolor='#3b4a60', relief='solid')
        s.configure('TLabelframe.Label', background=BG, foreground=ACCENT, font=('Segoe UI', 10, 'bold'))
        s.configure('TButton', background=PANEL, foreground=FG, padding=(10,6), bordercolor='#45566b')
        s.map('TButton', background=[('active','#34465d')], foreground=[('disabled','#687689')])
        s.configure('TMenubutton', background=PANEL, foreground=FG, padding=(8, 6),
                    arrowcolor=FG, bordercolor='#45566b')
        s.map('TMenubutton', background=[('active', '#34465d')])
        s.configure('Primary.TButton', background='#1474ad', foreground='white', font=('Segoe UI',10,'bold'))
        s.map('Primary.TButton', background=[('active','#218bca'),('disabled','#33475a')])
        s.configure('Treeview', background=PANEL, fieldbackground=PANEL, foreground=FG,
                    rowheight=max(28, round(self.root.winfo_fpixels('1i') * 0.28)))
        s.map('Treeview', background=[('selected', '#215681')], foreground=[('selected','white')])
        s.configure('Treeview.Heading', background=BG, foreground=ACCENT)
        s.configure('Toolbutton', background=PANEL, foreground=FG, padding=(10, 6))
        s.map('Toolbutton', background=[('selected', '#1474ad'), ('active', '#34465d')])
        for cls in ('TSpinbox','TCombobox'):
            s.configure(cls, fieldbackground=PANEL, background=PANEL, foreground=FG,
                        insertcolor=FG, arrowcolor=FG, bordercolor='#45566b')
            s.map(cls, fieldbackground=[('readonly',PANEL),('disabled','#303744')],
                  foreground=[('readonly',FG),('disabled',MUTED)])
        s.configure('TCheckbutton', background=BG, foreground=FG, indicatorbackground=PANEL)
        s.map('TCheckbutton', background=[('active',BG)], indicatorbackground=[('selected','#1474ad')])
        s.map('TSpinbox', bordercolor=[('invalid', '#ff986b')])
        self.root.option_add('*TCombobox*Listbox.background', PANEL)
        self.root.option_add('*TCombobox*Listbox.foreground', FG)

    def spin(self, parent, key, lo, hi, step=1, width=5):
        self.fields[key] = ttk.Spinbox(
            parent, from_=lo, to=hi, increment=step, width=width, textvariable=self.vars[key])
        return self.fields[key]

    def combo(self, parent, key, options, width=12):
        return ttk.Combobox(parent, values=options, textvariable=self.vars[key],
                            width=width, state='readonly')

    def build(self):
        tabs = ttk.Frame(self.root, padding=(16, 10, 16, 0))
        tabs.pack(fill='x')
        self.task = tk.StringVar(self.root, 'GIF')
        self.tabs = []
        for key, title in [('GIF', '콜라주 → GIF 생성'), ('개별 사진', '콜라주 → 개별 사진 분할'),
                           ('묶기', '개별 사진 → GIF 생성'), ('썸네일', '썸네일 만들기')]:
            tab = ttk.Radiobutton(tabs, text=title, style='Toolbutton', value=key,
                                  variable=self.task, command=self.switch_task)
            tab.pack(side='left', fill='x', expand=True, padx=2)
            index = len(self.tabs)
            tab.bind('<Left>', lambda event, i=index: self.select_tab(i-1))
            tab.bind('<Right>', lambda event, i=index: self.select_tab((i+1) % len(self.tabs)))
            self.tabs.append(tab)
        self.record_btn = ttk.Menubutton(tabs, text='작업 복구', width=-1)
        menu = tk.Menu(self.record_btn, tearoff=False)
        menu.add_command(label='현재 작업 기록…', command=self.checkpoint)
        menu.add_command(label='이전 작업 불러오기…', command=self.restore_workspace)
        menu.add_checkbutton(label='이번 실행 중 기록 갱신', variable=self.recording,
                             command=self.toggle_recording)
        menu.add_separator()
        menu.add_command(label='작업 기록 삭제…', command=self.delete_workspace)
        self.record_btn.configure(menu=menu)
        self.record_btn.pack(side='right', padx=2)
        self.sequence = SequencePanel(self.root, self.lock_sequence)
        self.sequence.bind('<Destroy>', lambda e: self.sequence.shutdown())
        self.thumbnails = ThumbnailPanel(self.root, self.lock_sequence, self.open_results)
        self.thumbnails.bind('<Destroy>', lambda e: self.thumbnails.shutdown())
        outer = self.collage_panel = ttk.Frame(self.root, padding=(16, 8, 16, 10))
        outer.pack(fill='both', expand=True)
        top = ttk.Frame(outer)
        top.pack(fill='x', pady=(0, 8))
        self.actions = []
        for title, command in [('새 작업', self.new_project), ('이미지 추가', self.open_image), ('폴더 추가', self.open_folder),
                               ('선택 제외', self.remove), ('목록 비우기', self.clear)]:
            button = ttk.Button(top, text=title, command=command, width=-1)
            button.pack(side='left', padx=(0, 6))
            self.actions.append(button)
        self.options_btn = ttk.Button(top, text='설정 접기', command=self.toggle_settings, width=-1)
        self.options_btn.pack(side='right')
        self.notice = ttk.Label(top, style='Muted.TLabel')
        self.preset_btn = ttk.Menubutton(top, text='프리셋', width=-1)
        self.preset_btn.pack(side='right', padx=(0, 6))
        self.preset_menu = tk.Menu(self.preset_btn, tearoff=False, bg=PANEL, fg=FG,
                                   activebackground='#1474ad', activeforeground='white')
        self.preset_btn.configure(menu=self.preset_menu)
        self.notice.pack(side='left', padx=4)
        self.load_preset_menu()

        footer = ttk.Frame(outer)
        footer.pack(side='bottom', fill='x', pady=(8, 0))
        self.single_btn = ttk.Button(footer, text='이 파일 저장', style='Primary.TButton',
                                     width=-1, command=self.save_one)
        self.single_btn.pack(side='right')
        self.save_btn = ttk.Button(footer, width=-1, command=self.save_checked)
        self.save_btn.pack(side='right', padx=5)
        self.count = ttk.Label(footer)
        self.count.pack(side='left')
        self.status = ttk.Label(footer, style='Muted.TLabel', width=1)
        self.status.pack(side='left', fill='x', expand=True, padx=10)

        output = ttk.Frame(outer)
        output.pack(side='bottom', fill='x', pady=(6, 0))
        self.split_mode = tk.StringVar(self.root, '자동 인식')
        ttk.Label(output, text='분할 방식', foreground=ACCENT).pack(side='left', padx=(0, 8))
        self.mode_buttons = []
        for choice in ('자동 인식', '수동 설정'):
            button = ttk.Radiobutton(output, text=choice, value=choice, variable=self.split_mode,
                                     style='Toolbutton', command=self.update_controls)
            button.pack(side='left', padx=(0, 3))
            self.mode_buttons.append(button)
        self.detection = tk.StringVar(self.root, DETECTION_NAMES[None])
        self.detection_combo = ttk.Combobox(output, textvariable=self.detection, state='readonly',
                                            values=list(DETECTION_NAMES.values()), width=10)
        self.detection_combo.pack(side='right')
        self.transfer_btn = ttk.Button(output, width=-1, command=self.transfer_photos)
        self.output_hint = ttk.Label(output, style='Muted.TLabel', width=1)
        self.output_hint.pack(side='left', fill='x', expand=True, padx=6)

        recovery = ttk.Frame(outer)
        recovery.pack(side='bottom', fill='x', pady=(6, 0))
        self.resume_btn = ttk.Button(recovery, text='이어서 저장', width=-1,
                                     command=lambda: self.recover('resume'))
        self.retry_btn = ttk.Button(recovery, text='실패만 재시도', width=-1,
                                    command=lambda: self.recover('retry'))
        self.folder_btn = ttk.Button(recovery, text='결과 폴더 열기', width=-1, command=self.open_results)
        self.stop_btn = ttk.Button(recovery, text='현재 파일 완료 후 중지', width=-1,
                                   command=self.stop_batch)
        self.reviewed_btn = ttk.Button(recovery, width=-1, command=self.save_reviewed)
        self.destination = ttk.Label(recovery, style='Muted.TLabel', width=1)
        self.destination.pack(side='left', fill='x', expand=True)
        self.progress = ttk.Frame(outer)
        self.summary = ttk.Label(self.progress, width=1)
        self.summary.pack(side='left', fill='x', expand=True)
        self.bar = ttk.Progressbar(self.progress, length=120)
        self.bar.pack(side='right')
        self.frame_status = ttk.Label(self.progress, style='Muted.TLabel')
        self.frame_status.pack(side='right', padx=8)

        self.followup = ttk.Frame(outer)
        self.pending_btn = ttk.Button(self.followup, text='확인 필요·보류만 체크',
                                      command=self.check_pending)
        self.correct_btn = ttk.Button(self.followup, text='수동으로 보정',
                                      command=lambda: self.check_pending(manual=True))
        self.restore_btn = ttk.Button(self.followup, text='선택 복원', command=self.restore_checks)
        opts = self.options = ttk.Frame(outer)
        opts.pack(fill='x', pady=(0, 8))
        opts.columnconfigure(0, weight=1, uniform='settings')
        opts.columnconfigure(1, weight=1, uniform='settings')
        grid = self.grid_opts = ttk.LabelFrame(opts, text='분할 설정', padding=6)
        anim = self.anim_opts = ttk.LabelFrame(opts, text='GIF 설정', padding=6)
        line = ttk.Frame(grid); line.pack(fill='x')
        for r,c in [(2,2),(3,3),(4,4),(2,3),(3,4)]:
            ttk.Button(line,width=-1,text=f'{r}×{c}',command=lambda r=r,c=c:self.preset(r,c)).pack(side='left',padx=(0,4))
        line = ttk.Frame(grid); line.pack(fill='x',pady=6)
        ttk.Label(line,text='행').pack(side='left'); self.spin(line,'rows',1,12).pack(side='left',padx=(5,14))
        ttk.Label(line,text='열').pack(side='left'); self.spin(line,'cols',1,12).pack(side='left',padx=5)
        ttk.Label(line,text='최대 12×12',style='Muted.TLabel').pack(side='left',padx=6)
        line = ttk.Frame(grid); line.pack(fill='x',pady=(0,6))
        ttk.Label(line,text='외곽(px)').pack(side='left'); self.spin(line,'outer',0,2000).pack(side='left',padx=(5,12))
        ttk.Label(line,text='간격(px)').pack(side='left'); self.gutter_spin=self.spin(line,'gutter',0,2000); self.gutter_spin.pack(side='left',padx=5)
        ttk.Checkbutton(grid,text='내부 격자선도 제거',variable=self.trim).pack(anchor='w')
        self.timing = ttk.Frame(anim)
        ttk.Label(self.timing, text='시간(ms)').pack(side='left')
        self.spin(self.timing, 'duration', 20, 10000, 10).pack(side='left', padx=(5,12))
        self.combo(self.timing, 'loop', ['무한 반복','한 번만'], 9).pack(side='left')
        self.photo_row = ttk.Frame(anim)
        ttk.Label(self.photo_row, text='사진 형식').pack(side='left')
        self.format_combo = self.combo(self.photo_row, 'photo_format', ['PNG', 'JPG'], 5)
        self.format_combo.pack(side='left', padx=6)
        self.quality_label = ttk.Label(self.photo_row, text='JPG 품질')
        self.quality_spin = self.spin(self.photo_row, 'quality', 1, 100, width=4)
        line = self.order_row = ttk.Frame(anim)
        line.pack(fill='x', pady=6)
        ttk.Label(line,text='순서').pack(side='left')
        self.combo(line,'direction',['가로 우선','세로 우선'],10).pack(side='left',padx=(5,8))
        ttk.Checkbutton(line,text='역순',variable=self.reverse).pack(side='left')
        self.bounce = ttk.Checkbutton(line,text='왕복',variable=self.pingpong)
        line = ttk.Frame(anim)
        line.pack(fill='x', pady=(0,6))
        ttk.Label(line,text='사용 장수').pack(side='left')
        self.spin(line,'limit',0,144,width=3).pack(side='left',padx=5)
        ttk.Label(line, text='0=전체', style='Muted.TLabel').pack(side='left')
        self.scale_row = ttk.Frame(line)
        ttk.Label(self.scale_row,text='최대 변').pack(side='left')
        self.spin(self.scale_row,'max_side',0,8192,64,width=4).pack(side='left',padx=5)
        self.background_row = ttk.Frame(anim)
        ttk.Label(self.background_row, text='배경').pack(side='left', padx=(0,8))
        self.combo(self.background_row,'background',['흰색','검정색'],7).pack(side='left')
        self.size_hint = ttk.Label(self.background_row, style='Muted.TLabel')
        self.size_hint.pack(side='left', padx=6)
        self.field_error = ttk.Label(opts, foreground='#ffb995')
        self.field_error.grid(row=1, column=0, columnspan=2, sticky='w')
        self.field_error.grid_remove()
        view = self.workspace = ttk.Frame(outer)
        view.pack(fill='both', expand=True)
        side = ttk.Frame(view)
        side.pack(side='left', fill='both', padx=(0, 10))
        tools = ttk.Frame(side)
        tools.pack(fill='x', pady=(0, 6))
        self.list_title = ttk.Label(tools, text='작업 목록', foreground=ACCENT)
        self.list_title.pack(side='left')
        self.review_btn = ttk.Button(tools, width=-1, command=self.next_review)
        self.series_btn = ttk.Button(tools, text='연속 검토', width=-1, command=self.review_series)
        for text, checked in [('전체 해제', False), ('전체 체크', True)]:
            ttk.Button(tools, text=text, width=-1, command=lambda v=checked: self.check_all(v)
                       ).pack(side='right', padx=2)
        details = ttk.Frame(side)
        details.pack(side='bottom', fill='x', pady=(6, 0))
        self.detail = tk.Text(details, height=3, width=1, wrap='char', bg=PANEL, fg=FG,
                              relief='flat', padx=6, pady=4, state='disabled', font=('Segoe UI', 10))
        detail_scroll = ttk.Scrollbar(details, command=self.detail.yview)
        detail_scroll.pack(side='right', fill='y')
        self.detail.configure(yscrollcommand=detail_scroll.set)
        self.detail.pack(fill='x', expand=True)
        self.tree = ttk.Treeview(side, columns=('check','file','state','size'),
                                 show='headings', selectmode='browse', height=4)
        for key, title, width in [('check','✓',36), ('file','파일명',142),
                                  ('state','상태',94), ('size','원본 크기',94)]:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, anchor='w' if key == 'file' else 'center')
        scroll = ttk.Scrollbar(side, command=self.tree.yview)
        scroll.pack(side='right', fill='y')
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(fill='both', expand=True)
        self.tree.bind('<<TreeviewSelect>>', self.preview_selected)
        self.tree.bind('<Button-1>', self.click_check)
        self.tree.bind('<space>', self.toggle_check)

        preview = ttk.Frame(view)
        preview.pack(fill='both', expand=True)
        modes = ttk.Frame(preview)
        modes.pack(fill='x', pady=(0, 6))
        self.mode = tk.StringVar(value='나란히')
        for name in ('원본', '재생', '나란히'):
            option = ttk.Radiobutton(modes, text=name, variable=self.mode, value=name,
                                      command=self.show_mode, style='Toolbutton')
            option.pack(side='left', padx=2)
            if name == '재생':
                self.frame_mode = option
        self.adjust_btn = ttk.Button(modes, text='100% · 이 파일만 조정', width=-1,
                                     command=self.adjust_current)
        self.adjust_btn.pack(side='right')
        bottom = ttk.Frame(preview)
        bottom.pack(side='bottom', fill='x', pady=(6, 0))
        for title, command in [('이전', lambda: self.step(-1)), ('일시정지', self.toggle),
                               ('다음', lambda: self.step(1)), ('처음', self.restart)]:
            button = ttk.Button(bottom, text=title, command=command, width=-1)
            button.pack(side='left', padx=(0, 3))
            if title == '일시정지':
                self.play_btn = button
            elif title == '다음':
                self.next_btn = button
        self.frame_label = ttk.Label(bottom, text='—', style='Muted.TLabel')
        self.frame_label.pack(side='right')
        panels = ttk.Frame(preview)
        panels.pack(fill='both', expand=True)
        panels.rowconfigure(0, weight=1)
        self.source_canvas = tk.Canvas(panels, bg=PANEL, highlightthickness=0, width=1, height=1)
        self.animation_canvas = tk.Canvas(panels, bg=PANEL, highlightthickness=0, width=1, height=1)
        for cv in (self.source_canvas, self.animation_canvas):
            cv.bind('<Configure>', self.schedule_refresh)
        self.compact = None
        self.root.bind('<Configure>', self.resize)
        self.update_list()

    def resize(self, event):
        if event.widget != self.root:
            return
        compact = event.width < 1000 or event.height < 680 or self.root.winfo_fpixels('1i') > 115
        if compact == self.compact:
            return
        self.compact = compact
        self.sync_output()
        self.mode.set('재생' if compact else '나란히')
        self.show_mode()
        self.grid_opts.grid(row=0, column=0, sticky='nsew', padx=(0, 3))
        self.anim_opts.grid(row=0, column=1, sticky='nsew', padx=(3, 0))
        if compact == bool(self.options.winfo_manager()):
            self.toggle_settings()
        self.fit_detail()

    def toggle_settings(self):
        if self.options.winfo_manager():
            self.options.pack_forget()
            self.options_btn.configure(text='설정 열기')
        else:
            self.options.pack(before=self.workspace, fill='x', pady=(0, 8))
            self.options_btn.configure(text='설정 접기')

        self.fit_detail()

    def fit_detail(self):
        self.detail.configure(height=1 if self.compact and self.options.winfo_manager() else 3)

    def show_mode(self):
        for col, (name, cv) in enumerate([('원본', self.source_canvas), ('재생', self.animation_canvas)]):
            visible = self.mode.get() in (name, '나란히')
            cv.master.columnconfigure(col, weight=int(visible), uniform='preview' if visible else '')
            if visible:
                cv.grid(row=0, column=col, sticky='nsew', padx=2)
            else:
                cv.grid_remove()
        self.schedule_refresh()

    def step(self, delta):
        if self.preview_frames:
            self.cancel_timer()
            self.playing = False
            self.play_btn.configure(text='재생')
            self.index = (self.index + delta) % len(self.preview_frames)
            self.show_frame()

    def toggle_recording(self):
        if self.recording.get():
            self.recording.set(False)
            self.checkpoint()

    def checkpoint(self, automatic=False):
        if self.busy or (automatic and not self.recording.get()):
            return True
        if not (self.work.items or self.sequence.paths or self.thumbnails.paths):
            if not automatic:
                messagebox.showinfo('작업 기록', '이미지를 먼저 추가하세요.', parent=self.root)
            return True
        if not automatic and not messagebox.askyesno(
                '현재 작업 기록', '네 탭의 경로, 설정, 보정과 진행 상태를 이 컴퓨터에 저장할까요?\n'
                '기존 기록 한 개를 교체합니다. 이번 실행에서 일괄 저장 종료·중지 및 앱 종료 시 갱신합니다.\n'
                f'{self.record_path}', parent=self.root):
            return False
        try:
            recovery.save(self.record_path, recovery.capture(self))
        except (OSError, ValueError) as exc:
            messagebox.showerror('작업 기록 실패', f'이전 기록은 유지됩니다.\n{exc}', parent=self.root)
            return False
        self.recording.set(True)
        return True

    def restore_workspace(self):
        if self.busy:
            return
        try:
            saved = recovery.load(self.record_path)
        except FileNotFoundError:
            messagebox.showinfo('작업 복구', '저장된 작업 기록이 없습니다.', parent=self.root)
            return
        except (OSError, ValueError) as exc:
            messagebox.showerror('작업 복구 실패', str(exc), parent=self.root)
            return
        if not messagebox.askyesno('이전 작업 복구 · 이번 실행에서 기록 갱신', saved.summary(), parent=self.root):
            return
        doc = saved.data
        self.work, self.last_pending = saved.work, saved.pending
        self.previous_checks = self.request = self.single_item = None
        self.folder = doc['folder']
        self.current = None
        for name, value in doc['controls'].items():
            self.vars[name].set(value)
        for name, value in doc['flags'].items():
            getattr(self, name).set(value)
        self.split_mode.set(doc['split'])
        self.detection.set(doc['detection'])
        self.task.set(doc['task'])
        self.switch_task()
        self.bar.configure(value=0)
        self.frame_status.configure(text='')
        self.summary.configure(text='작업 복구 · 목록과 저장 대상을 확인하세요.')
        if self.work.items:
            self.show_progress_panel()
        selected = next((i.id for i in self.work.items.values() if i.path == doc['current']), None)
        self.update_list(selected)
        seq, settings = self.sequence, saved.sequence
        seq.history.clear()
        seq.paths = list(settings.paths)
        seq.index = 0
        seq.fixed_size = settings.fixed_size
        seq.pinned.set(bool(settings.fixed_size))
        seq.duration.set(str(settings.duration))
        seq.limit.set(str(settings.max_side))
        seq.bg.set('흰색' if settings.background == 'white' else '검정색')
        seq.repeat.set('무한 반복' if settings.infinite else '한 번만')
        seq.rebuild()
        thumb = self.thumbnails
        thumb.limit.set(str(saved.thumbnail.limit))
        thumb.format.set(saved.thumbnail.format)
        thumb.paths, thumb.results = saved.thumb_paths, saved.results
        thumb.stamps = {p: file_stamp(p) for p in thumb.paths}
        thumb.folder, thumb.batch_settings = doc['thumb_folder'], saved.batch
        thumb.folder_btn.pack_forget()
        if thumb.folder:
            thumb.folder_btn.pack(side='right', before=thumb.save_btn, padx=6)
        thumb.rebuild()
        self.recording.set(True)

    def delete_workspace(self):
        if self.busy or not messagebox.askyesno(
                '작업 기록 삭제', '로컬 기록을 삭제하고 갱신을 끌까요? 화면 목록, 원본과 결과는 유지됩니다.',
                parent=self.root):
            return
        self.recording.set(False)
        try:
            self.record_path.unlink(missing_ok=True)
        except OSError as exc:
            messagebox.showerror('작업 기록 삭제 실패', str(exc), parent=self.root)

    def load_preset_menu(self):
        self.preset_menu.delete(0, 'end')
        self.preset_menu.add_command(label='현재 설정 저장…', command=self.save_current)
        self.preset_menu.add_separator()
        try:
            self.presets = load_presets(self.config_path)
        except (OSError, ValueError) as exc:
            self.presets = {}
            self.notice.configure(text='프리셋 읽기 실패')
            self.preset_menu.add_command(label='읽기 오류 확인…',
                                         command=lambda error=exc: self.preset_error(error))
        else:
            if not self.presets:
                self.preset_menu.add_command(label='저장된 프리셋 없음', state='disabled')
        for name in sorted(self.presets, key=str.casefold):
            self.preset_menu.add_command(label=name, command=lambda n=name: self.apply_preset(n))

        self.preset_menu.add_separator()
        self.preset_menu.add_command(label='검토 정보 저장…', command=self.export_reviews)
        self.preset_menu.add_command(label='검토 정보 불러오기…', command=self.import_reviews)
        self.preset_menu.add_command(label='전체 수동 재변환…', command=self.reexport)

    def export_reviews(self):
        if self.busy:
            return
        items = [item for item in self.work.checked if item.state in ('대기', '완료')
                 and item.override and item.review_digest is not None]
        if not items:
            messagebox.showinfo('검토 정보 저장', '검토를 마친 파일을 체크하세요.')
            return
        selected = filedialog.asksaveasfilename(title='검토 정보 저장', defaultextension=SUFFIX,
                                                filetypes=[('Grid to GIF 검토 정보', '*'+SUFFIX)],
                                                confirmoverwrite=False)
        if not selected:
            return
        path = Path(selected)
        if not path.name.lower().endswith(SUFFIX):
            path = Path(selected+SUFFIX)
        try:
            if path.exists() and not messagebox.askyesno('검토 정보 교체', f'{path} 파일을 교체할까요?'):
                return
            count = save_reviews(path, items)
        except (OSError, ValueError) as exc:
            messagebox.showerror('검토 정보 저장 실패', str(exc))
            return
        self.notice.configure(text=f'검토 정보 {count}건 저장')

    def import_reviews(self):
        if self.busy:
            return
        sources = [(item.id, item.path) for item in self.work.checked
                   if item.state == '대기' and item.override is None and item.job is None]
        if not sources:
            messagebox.showinfo('검토 정보 불러오기', '파일별 보정이 없는 대기 파일을 체크하세요.')
            return
        selected = filedialog.askopenfilename(title='검토 정보 불러오기',
                                               filetypes=[('Grid to GIF 검토 정보', '*'+SUFFIX)])
        if not selected:
            return
        self.busy = True
        self.update_controls()
        self.notice.configure(text='검토 정보 확인 중…')
        events = self.events

        def worker():
            try:
                matches, failed = match_reviews(Path(selected), sources)
                events.put(('reviews', matches, len(sources), failed, None))
            except Exception as exc:
                events.put(('reviews', {}, len(sources), 0, str(exc) or type(exc).__name__))

        try:
            threading.Thread(target=worker, name='review-import', daemon=True).start()
        except RuntimeError as exc:
            self.finish_import({}, len(sources), 0, str(exc))

    def finish_import(self, matches, total, failed, error):
        self.busy = False
        if error:
            self.notice.configure(text='검토 정보 불러오기 실패')
            self.update_controls()
            messagebox.showerror('검토 정보 불러오기 실패', error)
            return
        for key, (grid, digest) in matches.items():
            item = self.work.items[key]
            item.override, item.review_digest = grid, digest
            self.render(item)
        if self.current in matches:
            self.worker.invalidate(clear=True)
            self.preview_selected()
        self.update_controls()
        self.notice.configure(text=f'검토 정보 {len(matches)}건 복원')
        messagebox.showinfo('검토 정보 불러오기',
                            f'복원 {len(matches)}장 · 이름 또는 이미지 불일치 {total-len(matches)-failed}장'
                            f' · 읽기 또는 경계 오류 {failed}장')

    def preset_error(self, error):
        messagebox.showerror('프리셋 파일 오류',
                             f'{error}\n{self.config_path}\n기존 파일은 유지됩니다. 파일 형식과 접근 권한을 확인하세요.')

    def save_current(self):
        try:
            settings = self.settings()
        except ValueError as exc:
            messagebox.showerror('설정 오류', str(exc))
            return
        trim = self.trim.get()
        if not trim:
            # Preserve the disabled input for when grid removal is turned back on.
            raw = self.vars['gutter'].get()
            if raw.isdecimal() and len(raw) <= 4 and int(raw) <= 2000:
                settings = replace(settings, gutter=int(raw))
        name = simpledialog.askstring('현재 설정 저장', '공통 설정의 이름을 입력하세요. 파일별 보정은 제외됩니다.',
                                      parent=self.root)
        if name is None:
            return
        name = name.strip()
        if name in self.presets and not messagebox.askyesno('프리셋 교체', f'‘{name}’ 설정을 교체할까요?'):
            return
        try:
            validate_name(name)
        except ValueError as exc:
            messagebox.showerror('이름 오류', str(exc))
            return
        try:
            save_preset(self.config_path, name, Preset(settings, trim))
        except (OSError, ValueError) as exc:
            self.preset_error(exc)
            return
        self.load_preset_menu()
        self.notice.configure(text='저장 완료' if self.compact else f'저장 · {name}')

    def apply_preset(self, name):
        preset = self.presets[name]
        settings = preset.settings
        for key in self.fields:
            self.vars[key].set(str(getattr(settings, key)))
        self.vars['output'].set('개별 사진' if settings.output == 'photos' else 'GIF')
        self.vars['photo_format'].set(settings.photo_format)
        self.vars['direction'].set('세로 우선' if settings.column_first else '가로 우선')
        self.vars['loop'].set('무한 반복' if settings.infinite else '한 번만')
        self.vars['background'].set('흰색' if settings.background == 'white' else '검정색')
        self.reverse.set(settings.reverse)
        self.pingpong.set(settings.pingpong)
        self.trim.set(preset.trim)
        self.notice.configure(text='적용 완료' if self.compact else f'적용 · {name}')

    def select_review(self, key):
        self.tree.selection_set(key)
        self.tree.focus(key)
        self.tree.see(key)
        self.preview_selected()

    def next_review(self):
        if self.busy:
            return
        key = self.work.next_review(self.current)
        if key:
            self.select_review(key)

    def review_series(self):
        if self.busy:
            return
        # Snapshot once so skipping cannot cycle back to an earlier item.
        pending = self.work.pending_reviews
        if self.current in pending:
            start = pending.index(self.current)
            pending = pending[start:] + pending[:start]
        applied = skipped = 0
        for index, key in enumerate(pending, 1):
            self.select_review(key)
            outcome = self.adjust_current(sequence=(index, len(pending)))
            if outcome == 'skip':
                skipped += 1
            elif outcome == 'apply':
                applied += 1
            else:
                break
        self.notice.configure(text=f'검토 적용 {applied} · 건너뜀 {skipped} · 남음 {len(self.work.pending_reviews)}')

    def adjust_current(self, *, sequence=None):
        if self.busy or not self.current:
            return
        item = self.work.items[self.current]
        try:
            common = self.settings()
        except ValueError as exc:
            messagebox.showerror('설정 오류', str(exc))
            return
        pending = self.work.pending_reviews
        dialog = GridDialog(self.root, item, common, self.image,
                            more_reviews=not sequence and item.id in pending and len(pending) > 1,
                            sequence=sequence)
        if sequence and dialog.skipped is True:
            return 'skip'
        if dialog.restore or dialog.result is not None:
            item.stamp = file_stamp(item.path)
            item.override = None if dialog.restore else dialog.result
            if dialog.restore:
                item.review_digest = None
            elif item.id in pending:
                item.review_digest = dialog.review_digest
            if item.state in ('보류', '확인 필요'):
                item.state = '대기'
                item.job = None
                item.auto_note = ''
                self.update_controls()
            self.render(item)
            if dialog.advance is True and self.work.pending_reviews:
                self.next_review()
            else:
                reviewing = item.id in pending
                self.worker.invalidate(clear=reviewing)
                if reviewing:
                    self.reset_preview()
                self.refresh()
            return 'apply' if not dialog.restore else None

    def preset(self,r,c):
        self.vars['rows'].set(str(r)); self.vars['cols'].set(str(c))

    def schedule_refresh(self,*_):
        # Discard stale results immediately, including during resize debounce.
        self.worker.invalidate()
        if self.refresh_job is not None:
            self.root.after_cancel(self.refresh_job)
        self.refresh_job = self.root.after(110,self.refresh)

    def open_image(self):
        files = filedialog.askopenfilenames(
            title='같은 격자의 이미지를 선택하세요 (Ctrl 또는 Shift로 여러 장 선택)',
            filetypes=[('이미지', '*.jpg *.jpeg *.png *.webp *.bmp'), ('모든 파일', '*.*')])
        if files:
            self.add_files(files)

    def open_folder(self):
        folder = filedialog.askdirectory(title='바로 아래 이미지를 추가할 폴더 선택')
        if folder:
            try:
                self.add_files(folder_images(folder))
            except OSError as exc:
                messagebox.showerror('폴더 읽기 실패', str(exc))

    def add_files(self, files):
        if self.busy:
            return
        try:
            added, skipped = self.work.add(files)
        except (OSError, RuntimeError) as exc:
            messagebox.showerror('경로 확인 실패', str(exc))
            return
        self.notice.configure(text=f'추가 {added} · 중복 {skipped}')
        if added:
            self.update_list(self.current)

    def remove(self):
        if not self.busy and self.current:
            key = self.tree.next(self.current) or self.tree.prev(self.current)
            del self.work.items[self.current]
            self.update_list(key)

    def new_project(self):
        self.clear(reset=True)

    def clear(self, *, reset=False):
        if self.busy:
            return
        title = '새 작업' if reset else '목록 비우기'
        effect = '분할과 출력 설정도 초기화합니다.' if reset else '공통 설정은 유지합니다.'
        if self.work.items and not messagebox.askyesno(
                title, f'목록 {len(self.work.items)}장과 파일별 보정, 검토 및 복구 정보를 지울까요?\n'
                       f'{effect} 원본과 저장된 파일은 유지합니다.', parent=self.root):
            return
        self.work.items.clear()
        self.update_list()
        self.summary.configure(text='')
        self.frame_status.configure(text='')
        self.bar.configure(value=0)
        self.request = None
        self.single_item = None
        if reset:
            for key, value in self.defaults.items():
                if key != 'output':
                    self.vars[key].set(value)
            self.reverse.set(False)
            self.pingpong.set(False)
            self.trim.set(True)
            self.split_mode.set('자동 인식')
            self.detection.set(DETECTION_NAMES[None])
            self.mode.set('재생' if self.compact else '나란히')
            self.show_mode()
        self.notice.configure(text='새 작업 준비' if reset else '목록 비움 · 설정 유지')

    def update_list(self, key=None):
        self.tree.delete(*self.tree.get_children())
        for item in self.work.items.values():
            self.tree.insert('', 'end', iid=item.id)
            self.render(item)
        key = key or next(iter(self.work.items), None)
        if key:
            self.tree.selection_set(key)
            self.tree.focus(key)
            self.tree.see(key)
        self.preview_selected()
        self.update_controls()

    def render(self, item):
        state = '오류' if item.preview_error and item.state == '대기' else item.state
        if state == '대기' and item.review_digest is not None:
            state = '검토 완료'
        icon = {'완료': '✓', '실패': '!', '오류': '!', '대기': '○',
                '확인 필요': '?', '보류': '–', '검토 완료': '✓'}.get(state, '…')
        label = ('[개별] ' if item.override else '') + self.work.label(item)
        self.tree.item(item.id, values=('☑' if item.checked else '☐', label,
                                        f'{icon} {state}', item.size))
        if item.id == self.current:
            self.show_detail(item)

    def show_detail(self, item):
        preview = f'미리보기 · {item.preview_error}' if item and item.preview_error else ''
        lines = [str(item.path), preview, item.error,
                 f'최근 저장 경로 · {item.photo_paths[0] if item.photo_paths else item.result}' if item.result else ''] if item else ['이미지나 폴더를 추가하세요.']
        if item and item.override:
            grid = f'{item.override.rows}×{item.override.cols} · ' if item.override.rows else ''
            details = (item.override.measured.description() if item.override.measured else
                       f'외곽 {item.override.outer}px · 간격 {item.override.gutter}px')
            lines.insert(0, f'[개별] {grid}{details}')
        if item and item.auto_note:
            lines.insert(0, item.auto_note)
        if item and item.id == self.current and self.preview_warning:
            lines.insert(0, self.preview_warning)
        self.detail.configure(state='normal')
        self.detail.delete('1.0', 'end')
        self.detail.insert('1.0', '\n'.join(filter(None, lines)))
        self.detail.configure(state='disabled')

    def click_check(self, event):
        key = self.tree.identify_row(event.y)
        if key and self.tree.identify_column(event.x) == '#1':
            return self.toggle_check(key=key)

    def toggle_check(self, event=None, key=None):
        item = self.work.items.get(key or self.tree.focus())
        if item and not self.busy:
            item.checked = not item.checked
            self.render(item)
            self.update_controls()
        return 'break'

    def check_all(self, value):
        if not self.busy:
            for item in self.work.items.values():
                item.checked = value
                self.render(item)
            self.update_controls()

    @property
    def composing(self):
        return self.task.get() == '묶기'

    def transfer_photos(self):
        item = self.work.items.get(self.current)
        if self.busy or not item or not item.photo_paths or item.state != '완료':
            return
        self.sequence.transfer(item.photo_paths, self.open_sequence)

    def open_sequence(self):
        self.task.set('묶기')
        self.switch_task()

    def lock_sequence(self, busy):
        self.busy = busy
        self.update_controls()
        if not busy and self.task.get() == '썸네일':
            self.checkpoint(automatic=True)

    @property
    def extra_panel(self):
        if self.composing:
            return self.sequence
        if self.task.get() == '썸네일':
            return self.thumbnails
        return None

    def select_tab(self, index):
        if not self.busy:
            self.tabs[index].invoke()
            self.tabs[index].focus_set()
        return 'break'

    def switch_task(self):
        self.cancel_timer()
        self.sequence.pause()
        panel = self.extra_panel or self.collage_panel
        for other in (self.collage_panel, self.sequence, self.thumbnails):
            if other is not panel:
                other.pack_forget()
        panel.pack(fill='both', expand=True)
        if panel is self.collage_panel:
            self.vars['output'].set(self.task.get())

    def sync_output(self, *_):
        output = self.vars['output'].get()
        if not self.extra_panel:
            self.task.set(output)
        photos = output == '개별 사진'
        jpg = photos and self.vars['photo_format'].get() == 'JPG'
        self.anim_opts.configure(text='사진 설정' if photos else 'GIF 설정')
        self.frame_mode.configure(text='사진' if photos else '재생')
        self.format_combo.configure(state='readonly' if photos else 'disabled')
        self.quality_spin.configure(state='normal' if jpg else 'disabled')
        self.size_hint.configure(text='투명 영역 채우기' if photos else '최대 변 0 = 원본 크기')
        for widget in (self.photo_row, self.timing, self.scale_row, self.bounce,
                       self.background_row, self.quality_label, self.quality_spin, self.play_btn):
            widget.pack_forget()
        (self.photo_row if photos else self.timing).pack(fill='x', before=self.order_row)
        if jpg:
            self.quality_label.pack(side='left')
            self.quality_spin.pack(side='left', padx=6)
        if not photos:
            self.scale_row.pack(side='left', padx=4)
            self.bounce.pack(side='left', padx=6)
            self.play_btn.pack(side='left', before=self.next_btn, padx=(0,3))
        if not photos or jpg:
            self.background_row.pack(fill='x')
        if photos:
            self.cancel_timer()
            self.playing = False
        elif _ and _[0] == str(self.vars['output']):
            self.playing = True
        self.update_controls()

    def pending_batch_items(self):
        return [item for item in self.work.items.values()
                if item.id in self.last_pending and item.job is self.last_pending[item.id]
                and item.state in ('확인 필요', '보류')]

    def check_pending(self, manual=False):
        pending = self.pending_batch_items()
        if self.busy or not pending:
            return
        if self.previous_checks is None:
            self.previous_checks = {i.id: i.checked for i in self.work.items.values()}
        keys = {i.id for i in pending}
        for item in self.work.items.values():
            item.checked = item.id in keys
            self.render(item)
        if manual:
            self.split_mode.set('수동 설정')
            if not self.options.winfo_manager():
                self.toggle_settings()
            if self.mode.get() == '재생':
                self.mode.set('원본')
                self.show_mode()
            key = pending[0].id
            self.tree.selection_set(key)
            self.tree.focus(key)
            self.tree.see(key)
            self.preview_selected()
        self.update_controls()

    def restore_checks(self):
        if self.busy or self.previous_checks is None:
            return
        for item in self.work.items.values():
            if item.id in self.previous_checks:
                item.checked = self.previous_checks[item.id]
                self.render(item)
        self.previous_checks = None
        self.update_controls()

    def update_followup(self):
        if not self.work.items:
            self.last_pending.clear()
            self.previous_checks = None
        pending = self.pending_batch_items()
        for button, visible in ((self.pending_btn, pending), (self.correct_btn, pending),
                                (self.restore_btn, self.previous_checks)):
            if visible:
                button.pack(side='left', padx=(0, 5))
            else:
                button.pack_forget()
        if self.busy or not (pending or self.previous_checks):
            self.followup.pack_forget()
        elif not self.followup.winfo_manager():
            anchor = self.options if self.options.winfo_manager() else self.workspace
            self.followup.pack(side='bottom', fill='x', before=anchor)

    def update_controls(self):
        self.update_followup()
        for tab in [*self.tabs, self.record_btn]:
            tab.state(["disabled" if self.busy else "!disabled"])
        pending = len(self.work.pending_reviews)
        if pending:
            self.list_title.pack_forget()
            self.review_btn.configure(text=f'다음 검토 {pending}', state='disabled' if self.busy else 'normal')
            self.review_btn.pack(side='left')
            self.series_btn.configure(state='disabled' if self.busy else 'normal')
            self.series_btn.pack(side='left', padx=3)
        else:
            self.series_btn.pack_forget()
            self.review_btn.pack_forget()
            self.list_title.pack(side='left')
        automatic = self.split_mode.get() == '자동 인식'
        for button in self.mode_buttons:
            button.state(['disabled' if self.busy else '!disabled'])
        self.detection_combo.configure(state='disabled' if self.busy else 'readonly')
        if automatic:
            self.detection_combo.pack(side='right', before=self.output_hint)
        else:
            self.detection_combo.pack_forget()
        item = self.work.items.get(self.current)
        self.grid_opts.configure(text='수동 분할 설정 · 자동 저장에는 미적용' if automatic else '수동 분할 설정')
        scope = '개별 보정' if item and item.override else '공통 설정'
        self.output_hint.configure(text=(self.preview_hint or '자동 인식 대기') if automatic else
                                   f'수동 미리보기 · {scope} 적용')
        if (not self.busy and self.vars['output'].get() == '개별 사진' and item
                and item.state == '완료' and item.photo_paths):
            self.transfer_btn.configure(text=f'이 사진 {len(item.photo_paths)}장으로 GIF 만들기')
            self.transfer_btn.pack(side='right', before=self.output_hint, padx=5)
        else:
            self.transfer_btn.pack_forget()
        # Pending reviews load their own fresh source even during a preview refresh.
        ready = item and (self.image is not None or item.preview_error
                          or (item.job and item.state in ('확인 필요', '보류')))
        self.adjust_btn.configure(state='normal' if ready and not self.busy else 'disabled',
                                  text='100% · 이 파일만 조정' if self.image is not None else '이 파일만 조정')
        self.preset_btn.configure(state='disabled' if self.busy else 'normal')
        if not self.busy:
            self.single_btn.configure(text='이 파일 저장')
        self.single_btn.configure(state='normal' if self.current and (automatic or self.layout)
                                  and not self.busy else 'disabled')
        total = len(self.work.items)
        checked = len(self.work.checked)
        self.save_btn.configure(text=f'체크 {checked}장 일괄 저장…',
                                state='normal' if checked and not self.busy else 'disabled')
        errors = sum(bool(i.preview_error or i.error) for i in self.work.items.values())
        items = self.work.items.values()
        reviewed = targets(items, 'reviewed')
        if not self.busy and any(i.state == '대기' and i.review_digest is not None for i in items):
            self.reviewed_btn.configure(text=f'검토 완료 {len(reviewed)}장 저장…',
                                        state='normal' if reviewed else 'disabled')
            self.reviewed_btn.pack(side='left', before=self.destination, padx=(0, 5))
        else:
            self.reviewed_btn.pack_forget()
        resume = targets(items, 'resume')
        retry = targets(items, 'retry')
        for button, group in [(self.resume_btn, resume), (self.retry_btn, retry)]:
            button.configure(state='normal' if group and not self.busy else 'disabled')
        self.resume_btn.configure(text=f'이어서 저장 {len(resume)}')
        self.retry_btn.configure(text=f'실패만 재시도 {len(retry)}')
        self.folder_btn.configure(state='normal' if self.folder else 'disabled')
        if not self.busy:
            for button, visible in ((self.resume_btn, resume), (self.retry_btn, retry),
                                    (self.folder_btn, self.folder and total)):
                if visible and not button.winfo_manager():
                    button.pack(side='left', before=self.destination, padx=(0, 5))
                elif not visible:
                    button.pack_forget()
            self.destination.configure(text=str(self.folder or ''))
        self.count.configure(text=f'체크 {checked}/{total}장 · 오류 {errors}장')
        for index, button in enumerate(self.actions):
            button.configure(state='disabled' if self.busy or (index >= 3 and not total) else 'normal')
        if not total:
            self.progress.pack_forget()
            self.folder = None
            self.folder_btn.configure(state='disabled')
            self.destination.configure(text='')

    def preview_selected(self, event=None):
        selection = self.tree.selection()
        key = selection[0] if selection else None
        if event and key == self.current:
            return
        self.worker.invalidate(clear=not key or key != self.current)
        self.current = key
        self.field_error.grid_remove()
        self.cancel_timer()
        self.reset_preview()
        item = self.work.items.get(key)
        self.path = item.path if item else None
        self.show_detail(item)
        self.update_controls()
        if not item:
            self.status.configure(text='이미지를 추가해 주세요.')
            return
        self.playing = self.vars['output'].get() == 'GIF'
        # Settle conditional action rows before measuring the two preview canvases.
        self.workspace.update_idletasks()
        self.refresh()

    def reset_preview(self):
        self.preview_identity = self.preview_digest = None
        self.preview_hint = self.preview_warning = ''
        self.image = self.layout = self.visual_key = None
        self.source_photo = self.animation_photo = None
        self.preview_frames = []
        self.order = []
        self.source_canvas.delete('all')
        self.animation_canvas.delete('all')
        self.play_btn.configure(state='disabled')
        self.frame_label.configure(text='—')

    def settings(self, *, automatic=False):
        labels = {'rows': '행', 'cols': '열', 'outer': '외곽', 'gutter': '간격',
                  'duration': '프레임 시간', 'limit': '프레임 수', 'max_side': '최대 변', 'quality': 'JPG 품질'}
        # Automatic jobs replace the grid after detection. Manual geometry
        # (even an invalid draft) must not constrain the GIF controls.
        v = dict(rows=1, cols=1, outer=0, gutter=0) if automatic else {}
        output = OUTPUTS[self.vars['output'].get()]
        photo_format = self.vars['photo_format'].get()
        if output == 'photos':
            v.update(duration=200, max_side=0)
        for key in labels.keys() - v.keys():
            self.fields[key].state(['!invalid'])
        for key in labels:
            if key in v:
                continue
            field = self.fields[key]
            if key == 'gutter' and not self.trim.get():
                v[key] = 0
                continue
            low, high = int(field['from']), int(field['to'])
            if key == 'limit' and not automatic:
                high = max([v['rows'] * v['cols']] + [
                    len(item.override.measured.boxes) for item in self.work.items.values()
                    if item.override and isinstance(item.override.measured, Collage)])
            try:
                v[key] = int(self.vars[key].get())
                if not low <= v[key] <= high or (key == 'duration' and v[key] % 10):
                    raise ValueError
            except ValueError:
                if key == 'quality' and (output == 'gif' or photo_format == 'PNG'):
                    v[key] = 95
                    continue
                field.state(['invalid'])
                unit = 'ms (10ms 단위)' if key == 'duration' else ''
                raise ValueError(f'{labels[key]} 입력 범위는 {low}~{high}{unit}입니다.') from None
        return Settings(**v, output=output, photo_format=photo_format,
                        column_first=self.vars['direction'].get() == '세로 우선',
                        reverse=self.reverse.get(), pingpong=self.pingpong.get(),
                        infinite=self.vars['loop'].get() == '무한 반복',
                        background='white' if self.vars['background'].get() == '흰색' else 'black')

    def cancel_timer(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer); self.timer=None

    def refresh(self):
        if self.refresh_job is not None:
            self.root.after_cancel(self.refresh_job)
            self.refresh_job = None
        self.cancel_timer()
        self.gutter_spin.configure(state='normal' if self.trim.get() else 'disabled')
        automatic = self.split_mode.get() == '자동 인식'
        try:
            try:
                settings = self.settings()
            except ValueError:
                if not automatic:
                    raise
                settings = self.settings(automatic=True)
        except ValueError as exc:
            self.worker.invalidate()
            self.preview_failed(str(exc))
            return
        if not self.current:
            self.field_error.grid_remove()
            return
        item = self.work.items[self.current]
        settings = item.effective(settings)
        approved = item.review_digest if item.state == '대기' and item.override else None
        source, frame = self.source_canvas, self.animation_canvas
        request = Request(self.path, settings, (source.winfo_width(), source.winfo_height()),
                          (frame.winfo_width(), frame.winfo_height()), automatic,
                          DETECTION_MODES[self.detection.get()] if automatic else None,
                          review_digest=approved)
        self.preview_duration = settings.duration
        if (request.visual_key() == self.visual_key and self.same_source()
                and self.request.visual_key() == self.visual_key):
            self.update_playback()
            return
        self.request = request
        self.preview_hint = '자동 분석 중…' if automatic else ''
        if self.visual_key and (self.visual_key.automatic != automatic
                                or self.visual_key.collage != request.collage):
            self.preview_frames = []
            self.source_canvas.delete('all')
            self.animation_canvas.delete('all')
            self.frame_label.configure(text='—')
            self.field_error.grid_remove()
        self.update_controls()
        self.status.configure(text='미리보기 준비 중…')
        self.worker.submit(request)

    def same_source(self):
        try:
            return self.preview_identity == source_identity(self.path)
        except OSError:
            return False

    def preview_failed(self, message):
        self.cancel_timer()
        self.reset_preview()
        self.field_error.configure(text=f"{self.split_mode.get()} · {message}", wraplength=max(200, self.root.winfo_width()-48))
        self.field_error.grid()
        if self.current:
            item = self.work.items[self.current]
            item.preview_error = message
            self.status.configure(text=f'미리보기 오류 · {message}')
            self.render(item)
        self.update_controls()

    def apply_preview(self, result, error):
        if error:
            if isinstance(error, ReviewChanged) and self.current:
                item = self.work.items[self.current]
                if item.state == '대기' and item.review_digest == self.request.review_digest:
                    item.state = '확인 필요'
                    item.job = Job(item.id, item.path, self.request.settings, item.path.parent,
                                   collage=None, review_digest=item.review_digest)
                    item.auto_note = str(error)
            self.preview_failed(str(error))
            return
        self.field_error.grid_remove()
        self.preview_identity = result.identity
        if not self.same_source():
            self.reset_preview()
            self.schedule_refresh()
            return
        self.preview_digest = result.digest
        self.preview_hint, self.preview_warning = result.hint, result.warning
        if result.warning:
            self.field_error.configure(text=result.warning, wraplength=max(200, self.root.winfo_width()-48))
            self.field_error.grid()
        self.visual_key = self.request.visual_key()
        self.image, self.layout, self.order = result.original, result.layout, result.order
        self.output_size = result.size
        self.preview_frames = result.frames
        self.index = 0
        item = self.work.items[self.current]
        item.preview_error = ''
        item.size = f'{self.image.width}×{self.image.height}'
        self.draw_source(result.source, result.coords)
        self.show_frame()
        self.update_playback()
        self.render(item)
        self.update_controls()

    def update_playback(self):
        layout = self.layout
        duration = self.preview_duration
        width, height = self.output_size
        label = '콜라주' if layout.irregular else f'{layout.rows}×{layout.cols}'
        size = f'{width}×{height}px'
        if self.request.settings.output == 'photos':
            if layout.irregular:
                size = '각 영역 원본 크기'
            text = f'{label} · 사진 {len(self.order)}장 · {size}'
        else:
            text = (f'{label} · {len(self.order)}프레임 · {size}'
                    f' · {len(self.order)*duration/1000:.2f}초/회 · {1000/duration:.1f} FPS')
        if any(layout.remainder):
            text += f' · 잔여 {layout.remainder[0]}/{layout.remainder[1]}px 제외'
        if self.preview_warning:
            text = f'{self.preview_hint} · {text}'
        self.status.configure(text=text)
        self.play_btn.configure(state='normal', text='일시정지' if self.playing else '재생')
        self.cancel_timer()
        if self.playing and not self.extra_panel and self.vars['output'].get() == 'GIF':
            self.timer = self.root.after(duration, self.tick)

    def draw_source(self, image, coords):
        cv = self.source_canvas
        w, h = cv.winfo_width(), cv.winfo_height()
        size = image.size
        first = {i: n+1 for n, i in reversed(list(enumerate(self.order)))}
        self.source_photo = ImageTk.PhotoImage(image)
        cv.delete('all'); ox=(w-size[0])/2; oy=(h-size[1])/2
        cv.create_image(w/2,h/2,image=self.source_photo)
        for i,(a,b,c,d) in enumerate(coords):
            if c-a<16 or d-b<16: continue
            x,y=ox+a+4,oy+b+4
            cv.create_text(x+1,y+1,text=str(first.get(i,'–')),fill='black',anchor='nw',font=('Segoe UI',10,'bold'))
            cv.create_text(x,y,text=str(first.get(i,'–')),fill='white',anchor='nw',font=('Segoe UI',10,'bold'))

    def show_frame(self):
        if not self.preview_frames: return
        cv=self.animation_canvas
        self.animation_photo=ImageTk.PhotoImage(self.preview_frames[self.index])
        cv.delete('all'); cv.create_image(cv.winfo_width()/2,cv.winfo_height()/2,image=self.animation_photo)
        self.frame_label.configure(text=f'{self.index+1} / {len(self.preview_frames)}')

    def tick(self):
        self.timer=None
        if not self.playing or not self.preview_frames: return
        if self.index+1==len(self.preview_frames) and self.vars['loop'].get()=='한 번만':
            self.playing=False; self.play_btn.configure(text='재생'); return
        self.index=(self.index+1)%len(self.preview_frames); self.show_frame()
        self.timer=self.root.after(self.preview_duration,self.tick)

    def toggle(self):
        if not self.preview_frames: return
        self.playing=not self.playing; self.cancel_timer()
        self.play_btn.configure(text='일시정지' if self.playing else '재생')
        if self.playing:
            if self.index==len(self.preview_frames)-1: self.index=0; self.show_frame()
            self.timer=self.root.after(self.preview_duration,self.tick)

    def restart(self):
        if not self.preview_frames: return
        self.index=0; self.cancel_timer(); self.show_frame()
        if self.vars['output'].get() == '개별 사진':
            return
        self.playing=True
        self.play_btn.configure(text='일시정지')
        self.timer=self.root.after(self.preview_duration,self.tick)

    def save_one(self):
        if self.split_mode.get() == '자동 인식':
            self.auto_save()
        else:
            self.save_selected()

    def protect_preview(self, job):
        if (job.automatic and job.id == self.current and self.preview_digest
                and self.visual_key and job.collage == self.visual_key.collage):
            return replace(job, review_digest=self.preview_digest)
        return job

    def save_checked(self):
        items = self.work.checked
        if self.busy or not items:
            return
        automatic = self.split_mode.get() == '자동 인식'
        try:
            settings = self.settings(automatic=automatic)
        except ValueError as exc:
            messagebox.showerror('저장 설정 오류', str(exc))
            return
        folder = self.choose_folder(items)
        if folder:
            mode = DETECTION_MODES[self.detection.get()] if automatic else False
            jobs = snapshot(items, settings, folder, automatic=automatic, collage=mode)
            self.start_batch(tuple(self.protect_preview(job) for job in jobs))

    def auto_save(self):
        if self.busy or not self.current:
            return
        selection = self.tree.selection()
        if not selection:
            return
        item = self.work.items[selection[0]]
        try:
            settings = self.settings(automatic=True)
            folder = self.choose_folder([item]) if settings.output == 'photos' else item.path.parent
            if not folder:
                return
            job = Job(item.id, item.path, settings, folder,
                      automatic=True, collage=DETECTION_MODES[self.detection.get()])
            job = self.protect_preview(job)
        except ValueError as exc:
            messagebox.showerror('저장 설정 오류', str(exc))
            return
        self.busy = True
        self.update_controls()
        item.stamp = file_stamp(item.path)
        self.summary.configure(text=f'자동 분석 중 · {job.path.name}')
        self.frame_status.configure(text='')
        self.bar.configure(maximum=1, value=0)
        self.show_progress_panel()
        events = self.events

        def worker():
            try:
                result = process(job, lambda u: events.put(('auto', u)))
            except Exception as exc:
                result = Update(job, '실패', error=f'{type(exc).__name__} {exc}')
            events.put(('auto', result))

        try:
            threading.Thread(target=worker, name='auto-save', daemon=True).start()
        except RuntimeError as exc:
            self.auto_event(Update(job, '실패', error=str(exc)))

    def refresh_changed_preview(self, update):
        if (update.job.automatic and update.job.id == self.current
                and update.state == '확인 필요' and update.job.review_digest is not None):
            self.worker.invalidate(clear=True)
            self.reset_preview()
            self.schedule_refresh()

    def auto_event(self, update):
        job = update.job
        if update.frame:
            self.frame_status.configure(text=f'진행 {update.frame}/{update.total}')
            self.summary.configure(text=f'자동 저장 중 · {job.path.name}')
            self.bar.configure(maximum=update.total, value=update.frame)
            return
        self.busy = False
        self.refresh_changed_preview(update)
        item = self.work.items[job.id]
        self.frame_status.configure(text='')
        item.photo_paths = ()
        if update.result:
            # Keep per-file edits independent.
            apply_update(item, update)
            self.folder = job.folder if job.settings.output == 'gif' else update.result
            self.bar.configure(maximum=1, value=1)
            message = item.auto_note
        else:
            # Keep earlier output paths and interrupted batch recovery jobs.
            self.bar.configure(maximum=1, value=0)
            reason = update.error or update.cause or '저장 결과를 확인하세요.'
            message = f'자동 저장 {update.state} · {reason.splitlines()[0]}'
            item.auto_note = f'자동 저장 {update.state} · {reason}'
            if update.state in ('보류', '확인 필요'):
                # Never replace an interrupted or failed batch's recovery snapshot.
                if not (item.job and item.state in ('미처리', '실패')):
                    apply_update(item, update)
                item.auto_note = '자동 저장 ' + review_note(update)
        self.summary.configure(text=message)
        self.render(item)
        self.update_controls()

    def save_selected(self):
        if self.busy or not self.current or self.image is None:
            return
        item = self.work.items[self.current]
        try:
            common = self.settings()
            settings = item.effective(common)
            layout, order = settings.plan(self.image)
            digest = item.review_digest
            if digest is None and item.state in ('보류', '확인 필요'):
                # Auto detection reads the file again and may have seen newer pixels.
                digest = pixel_digest(self.image)
            if settings.output != 'gif':
                folder = self.choose_folder([item])
                if folder:
                    self.start_batch((Job(item.id, item.path, settings, folder, review_digest=digest),))
                return
        except ValueError as exc:
            messagebox.showerror('설정 오류', str(exc))
            return
        ms, size = settings.duration, settings.max_side
        loop, bg = settings.infinite, settings.background
        selected = filedialog.asksaveasfilename(
            initialdir=self.path.parent, initialfile=self.path.stem+'_animated.gif',
            defaultextension='.gif', filetypes=[('GIF', '*.gif')], confirmoverwrite=False)
        if not selected:
            return
        try:
            dest = single_destination(self.path, selected)
            overwrite = dest.exists()
        except (OSError, ValueError, RuntimeError) as exc:
            messagebox.showerror('저장 오류', str(exc))
            return
        if overwrite and not messagebox.askyesno('덮어쓰기 확인', f'{dest}\n기존 파일을 교체할까요?'):
            return
        item.stamp = file_stamp(item.path)
        self.single_item = item
        item.photo_paths = ()
        self.single_item.auto_note = ''
        self.single_item.job = None
        self.single_item.state = '처리 중'
        self.single_item.error = ''
        self.render(self.single_item)
        self.progress.pack_forget()
        self.busy = True
        self.update_controls()
        self.single_btn.configure(text='GIF 제작 중…')
        image = self.image
        job = Job(self.single_item.id, self.single_item.path, settings, dest.parent,
                  review_digest=digest)

        def worker():
            try:
                source = load_image(job.path) if job.review_digest is not None else image
                changed = changed_review(job, source)
                if changed:
                    self.events.put(('review_changed', changed))
                    return
                export_layout, export_order = settings.plan(source) if job.review_digest else (layout, order)
                result = save_gif(source, export_layout, export_order, dest, ms, size, loop, bg,
                                  lambda n, t: self.events.put(('progress', n, t)),
                                  overwrite=overwrite)
                self.events.put(('done',dest,result))
            except Exception as e: self.events.put(('error', explain_failure('write', e)))
        threading.Thread(target=worker,daemon=True).start()

    def save_reviewed(self):
        if self.busy:
            return
        items = targets(self.work.items.values(), 'reviewed')
        if not items:
            return
        try:
            settings = self.settings()
        except ValueError as exc:
            messagebox.showerror('저장 설정 오류', str(exc))
            return
        folder = self.choose_folder(items)
        if folder:
            self.start_batch(snapshot(items, settings, folder))

    def choose_folder(self, items):
        folder = filedialog.askdirectory(title='결과를 저장할 폴더 선택',
                                         initialdir=items[0].path.parent)
        return Path(folder) if folder else None

    def reexport(self):
        if self.busy:
            return
        items = targets(self.work.items.values(), 'all')
        if not items or not messagebox.askyesno(
                '전체 재변환', f'체크 여부와 관계없이 {len(items)}장을 현재 설정으로 변환할까요?\n'
                           '기존 결과는 유지하고 파일명이 겹치면 번호를 붙입니다.'):
            return
        try:
            settings = self.settings()
        except ValueError as exc:
            messagebox.showerror('설정 오류', str(exc))
            return
        folder = self.choose_folder(items)
        if folder:
            self.start_batch(snapshot(items, settings, folder))

    def recover(self, mode):
        if self.busy:
            return
        items = targets(self.work.items.values(), mode)
        if not items:
            return
        settings = None
        if mode == 'retry':
            use_current = messagebox.askyesnocancel(
                '실패만 재시도', f'실패한 {len(items)}장에 현재 화면 설정을 적용할까요?\n'
                '예 — 현재 설정으로 다시 저장\n아니요 — 파일별 이전 설정으로 다시 저장\n'
                '자동 저장 작업은 다시 인식합니다.\n취소 — 돌아가기')
            if use_current is None:
                return
            if use_current:
                try:
                    settings = self.settings(automatic=all(item.job.automatic for item in items))
                except ValueError as exc:
                    messagebox.showerror('설정 오류', str(exc))
                    return
        folder = None
        folders = {item.job.folder for item in items}
        if not all(path.is_dir() for path in folders):
            if not messagebox.askokcancel('저장 폴더 확인', '이전 폴더가 없습니다. 복구할 파일의 새 폴더를 선택하세요.'):
                return
            folder = self.choose_folder(items)
            if not folder:
                return
        elif mode == 'retry' and any(i.error.startswith('쓰기 실패') for i in items):
            if messagebox.askyesno('저장 폴더 확인', '쓰기 실패가 있었습니다. 새 폴더에 저장할까요?'):
                folder = self.choose_folder(items)
                if not folder:
                    return
        if mode == 'resume':
            for item in items:
                if item.stamp is None or file_stamp(item.path) != item.stamp:
                    item.state, item.checked = '확인 필요', False
                    item.auto_note = recovery.CHANGED
                    item.override = item.review_digest = item.job = None
                    self.render(item)
            items = targets(items, mode)
            self.update_controls()
        self.start_batch(recovery_jobs(items, settings, folder))

    def open_results(self, folder=None):
        folder = folder or self.folder
        try:
            if not folder or not Path(folder).is_dir():
                raise NotADirectoryError(f'결과 폴더를 찾을 수 없습니다. {folder}')
            if sys.platform == 'win32':
                os.startfile(folder)
            else:
                subprocess.Popen(['open' if sys.platform == 'darwin' else 'xdg-open', str(folder)])
        except OSError as exc:
            messagebox.showerror('폴더 열기 실패', str(exc))

    def show_progress_panel(self):
        anchor = self.options if self.options.winfo_manager() else self.workspace
        self.progress.pack(side='bottom', fill='x', pady=(6, 0), before=anchor)

    def start_batch(self, jobs):
        if self.busy or not jobs:
            return
        self.busy = True
        if any(job.automatic for job in jobs):
            self.last_pending.clear()
            self.previous_checks = None
        self.stop = threading.Event()
        self.batch_ids = frozenset(j.id for j in jobs)
        self.remaining = {j.id: j for j in jobs}
        self.total = len(jobs)
        self.success = self.failed = self.unprocessed = 0
        self.review = self.held = 0
        self.folder = jobs[0].folder
        self.bar.configure(maximum=self.total, value=0)
        self.summary.configure(text=f'처리 0/{self.total}장')
        self.frame_status.configure(text='')
        self.show_progress_panel()
        self.stop_btn.configure(state='normal', text='현재 파일 완료 후 중지')
        self.stop_btn.pack(side='left', before=self.destination, padx=(0, 5))
        for button in (self.resume_btn, self.retry_btn, self.folder_btn):
            button.pack_forget()
        for job in jobs:
            item = self.work.items[job.id]
            item.stamp = file_stamp(item.path)
            item.auto_note = ''
            apply_update(item, Update(job, '대기'))
            self.render(item)
        self.update_controls()
        events, stop = self.events, self.stop

        def worker():
            failure = '작업 스레드가 예기치 않게 종료되었습니다.'
            try:
                run_jobs(jobs, events.put, stop)
                failure = None
            except Exception as exc:
                failure = f'{type(exc).__name__} {exc}'
            finally:
                events.put(('finished', failure))

        try:
            threading.Thread(target=worker, daemon=True).start()
        except RuntimeError as exc:
            self.finish_batch(str(exc))

    def stop_batch(self):
        self.stop.set()
        self.stop_btn.configure(text='중지 요청됨', state='disabled')

    def batch_event(self, update):
        job = update.job
        if update.frame:
            self.frame_status.configure(text=f'진행 {update.frame}/{update.total}')
            return
        self.refresh_changed_preview(update)
        item = self.work.items[job.id]
        apply_update(item, update)
        self.render(item)
        if update.state == '처리 중':
            self.folder = job.folder
            self.destination.configure(text=f'{job.path.name} → {self.folder}')
            self.frame_status.configure(text='자동 분석 중' if job.automatic else '불러오는 중')
            return
        if self.total == 1 and update.result and job.settings.output != 'gif':
            self.folder = update.result
        if job.automatic and update.state in ('확인 필요', '보류'):
            self.last_pending[job.id] = job
        self.remaining.pop(job.id)
        self.success += update.state == '완료'
        self.failed += update.state == '실패'
        self.review += update.state == '확인 필요'
        self.held += update.state == '보류'
        self.unprocessed += update.state == '미처리'
        self.frame_status.configure(text='')
        self.show_progress()

    def show_progress(self, prefix='처리'):
        done = self.success + self.failed + self.review + self.held
        skipped = f'확인 필요 {self.review} · 보류 {self.held} · ' if self.review or self.held else ''
        self.bar.configure(value=done)
        self.summary.configure(text=f'{prefix} {done}/{self.total}장 · 성공 {self.success} · '
                                    f'{skipped}실패 {self.failed} · 미처리 {self.unprocessed}')

    def finish_batch(self, failure):
        if self.remaining and not failure:
            failure = '일부 파일의 저장 결과를 받지 못했습니다.'
        for job in list(self.remaining.values()):
            active = self.work.items[job.id].state == '처리 중'
            self.batch_event(Update(job, '실패' if active else '미처리',
                                    error=f'작업 중단 · 결과 파일을 확인하세요.\n{failure}' if active else ''))
        prefix = '중지' if self.unprocessed else '처리'
        self.show_progress('비정상 종료' if failure else prefix)
        self.busy = False
        self.stop_btn.pack_forget()
        self.update_controls()
        if self.current in self.batch_ids and self.work.items[self.current].state == '완료':
            # A repaired source may have replaced a file that failed to preview.
            self.preview_selected()
        self.checkpoint(automatic=True)
        if failure:
            messagebox.showerror('저장 작업 중단', f'처리 결과를 확인한 후 다시 시도하세요.\n{failure}')

    def poll(self):
        self.sequence.poll()
        self.thumbnails.poll()
        self.source_checks = (self.source_checks + 1) % 20
        if (not self.source_checks and not self.busy and self.current and self.preview_identity
                and self.visual_key and self.visual_key.automatic
                and self.refresh_job is None and not self.same_source()):
            self.reset_preview()
            self.schedule_refresh()
        result = self.worker.take()
        if result is not None:
            try:
                self.apply_preview(*result)
            except (tk.TclError, MemoryError) as exc:
                self.preview_failed(str(exc) or '미리보기 메모리가 부족합니다.')
        try:
            while True:
                event=self.events.get_nowait()
                if isinstance(event, Update):
                    self.batch_event(event)
                    continue
                if event[0] == 'reviews':
                    self.finish_import(*event[1:])
                    continue
                if event[0] == 'auto':
                    self.auto_event(event[1])
                    continue
                if event[0] == 'finished':
                    self.finish_batch(event[1])
                    continue
                if event[0] == 'review_changed':
                    self.busy = False
                    apply_update(self.single_item, event[1])
                    self.render(self.single_item)
                    self.update_controls()
                    self.notice.configure(text='원본 변경 · 다시 검토하세요.')
                    continue
                if event[0]=='progress': self.single_btn.configure(text=f'제작 중 {event[1]}/{event[2]}')
                else:
                    self.busy = False
                    item = self.single_item
                    item.state = '완료' if event[0] == 'done' else '실패'
                    item.result = event[1] if event[0] == 'done' else None
                    item.error = '' if item.result else event[1]
                    if item.result:
                        self.folder = item.result.parent
                    self.render(item)
                    self.update_controls()
                    if event[0]=='done': messagebox.showinfo('GIF 저장 완료',f'{event[1]}\n\n{event[2][0]}×{event[2][1]}px')
                    else: messagebox.showerror('GIF 저장 실패',event[1])
        except queue.Empty: pass
        self.poll_job = self.root.after(20, self.poll)

    def on_destroy(self, event):
        if event.widget == self.root:
            self.worker.close()

    def close(self):
        if self.busy:
            messagebox.showinfo('저장 중','저장이 끝난 뒤 종료해 주세요.'); return
        if not self.checkpoint(automatic=True) and not messagebox.askyesno(
                '종료 확인', '최근 변경 사항을 기록하지 않고 종료할까요?', parent=self.root):
            return
        self.cancel_timer()
        if self.refresh_job is not None:
            self.root.after_cancel(self.refresh_job)
        self.root.after_cancel(self.poll_job)
        self.root.destroy()


def main():
    root=tk.Tk(); App(root); root.mainloop()


if __name__=='__main__': main()
