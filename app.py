"""Grid to GIF – standalone Tkinter desktop app."""
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from PIL import Image, ImageDraw, ImageTk
from gif_grid import load_image, output_size, make_frame, save_gif, single_destination
from batch import Settings, convert

BG = '#141a24'
PANEL = '#202938'
FG = '#e9eef7'
MUTED = '#aab9cc'
ACCENT = '#69c4f5'


class App:
    def __init__(self, root):
        self.root = root
        root.title('Grid to GIF | 이미지 분할 · GIF 제작')
        root.geometry('1120x760')
        root.minsize(850, 610)
        root.configure(bg=BG)
        self.image = self.path = None
        self.paths = []
        self.layout = None
        self.order = []
        self.preview_frames = []
        self.source_photo = self.animation_photo = None
        self.timer = self.refresh_job = None
        self.index = 0
        self.preview_duration = 200
        self.playing = True
        self.busy = False
        self.events = queue.Queue()
        self.vars = {k: tk.StringVar(value=v) for k,v in dict(
            rows='3', cols='3', outer='0', gutter='0', duration='200', limit='0',
            max_side='0', direction='가로 우선', background='흰색', loop='무한 반복').items()}
        self.reverse = tk.BooleanVar(value=False)
        self.pingpong = tk.BooleanVar(value=False)
        self.trim = tk.BooleanVar(value=True)
        self.configure_style()
        self.build()
        for v in [*self.vars.values(), self.reverse, self.pingpong, self.trim]:
            v.trace_add('write', self.schedule_refresh)
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.root.after(80, self.poll)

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
        s.configure('Primary.TButton', background='#1474ad', foreground='white', font=('Segoe UI',10,'bold'))
        s.map('Primary.TButton', background=[('active','#218bca'),('disabled','#33475a')])
        for cls in ('TSpinbox','TCombobox'):
            s.configure(cls, fieldbackground=PANEL, background=PANEL, foreground=FG,
                        insertcolor=FG, arrowcolor=FG, bordercolor='#45566b')
            s.map(cls, fieldbackground=[('readonly',PANEL),('disabled','#303744')],
                  foreground=[('readonly',FG),('disabled',MUTED)])
        s.configure('TCheckbutton', background=BG, foreground=FG, indicatorbackground=PANEL)
        s.map('TCheckbutton', background=[('active',BG)], indicatorbackground=[('selected','#1474ad')])
        self.root.option_add('*TCombobox*Listbox.background', PANEL)
        self.root.option_add('*TCombobox*Listbox.foreground', FG)

    def spin(self, parent, key, lo, hi, step=1, width=6):
        return ttk.Spinbox(parent, from_=lo, to=hi, increment=step, width=width,
                           textvariable=self.vars[key])

    def combo(self, parent, key, options, width=12):
        return ttk.Combobox(parent, values=options, textvariable=self.vars[key],
                            width=width, state='readonly')

    def build(self):
        outer = ttk.Frame(self.root, padding=16)
        outer.pack(fill='both', expand=True)
        ttk.Label(outer,text='Grid to GIF',style='Title.TLabel').pack(anchor='w')
        ttk.Label(outer,text='같은 형식의 이미지를 여러 장 선택하면 공통 설정으로 각각 GIF를 만듭니다.',style='Muted.TLabel').pack(anchor='w',pady=(0,10))
        top = ttk.Frame(outer); top.pack(fill='x',pady=(0,10))
        self.open_btn = ttk.Button(top, text='이미지 선택…', command=self.open_image)
        self.open_btn.pack(side='left')
        self.picker = ttk.Combobox(top, state='disabled', width=20)
        self.picker.pack(side='left', padx=6, fill='x', expand=True)
        self.picker.bind('<<ComboboxSelected>>', self.preview_selected)
        self.remove_btn = ttk.Button(top, text='목록에서 제외', command=self.remove, state='disabled')
        self.remove_btn.pack(side='left', padx=(0, 6))
        self.path_label = ttk.Label(top, text='JPG · PNG · WEBP · BMP', style='Muted.TLabel')
        self.path_label.pack(side='left', padx=(0, 10))
        self.save_btn = ttk.Button(top,text='GIF 저장…',style='Primary.TButton',command=self.save,state='disabled')
        self.save_btn.pack(side='right')
        opts = ttk.Frame(outer); opts.pack(fill='x')
        opts.columnconfigure(0,weight=1); opts.columnconfigure(1,weight=1)
        grid = ttk.LabelFrame(opts,text='01  분할 설정',padding=10); grid.grid(row=0,column=0,sticky='nsew',padx=(0,6))
        anim = ttk.LabelFrame(opts,text='02  GIF 설정',padding=10); anim.grid(row=0,column=1,sticky='nsew',padx=(6,0))
        line = ttk.Frame(grid); line.pack(fill='x')
        for r,c in [(2,2),(3,3),(4,4),(2,3),(3,4)]:
            ttk.Button(line,text=f'{r}×{c}',command=lambda r=r,c=c:self.preset(r,c)).pack(side='left',padx=(0,4))
        line = ttk.Frame(grid); line.pack(fill='x',pady=6)
        ttk.Label(line,text='행').pack(side='left'); self.spin(line,'rows',1,12).pack(side='left',padx=(5,14))
        ttk.Label(line,text='열').pack(side='left'); self.spin(line,'cols',1,12).pack(side='left',padx=5)
        ttk.Label(line,text='최대 12×12',style='Muted.TLabel').pack(side='left',padx=6)
        line = ttk.Frame(grid); line.pack(fill='x',pady=(0,6))
        ttk.Label(line,text='외곽 (px)').pack(side='left'); self.spin(line,'outer',0,2000).pack(side='left',padx=(5,12))
        ttk.Label(line,text='격자 간격 (px)').pack(side='left'); self.gutter_spin=self.spin(line,'gutter',0,2000); self.gutter_spin.pack(side='left',padx=5)
        ttk.Checkbutton(grid,text='내부 격자선도 제거',variable=self.trim).pack(anchor='w')
        line = ttk.Frame(anim); line.pack(fill='x')
        ttk.Label(line,text='프레임 시간(ms)').pack(side='left'); self.spin(line,'duration',20,10000,10).pack(side='left',padx=(5,12))
        self.combo(line,'loop',['무한 반복','한 번만'],9).pack(side='left')
        line = ttk.Frame(anim); line.pack(fill='x',pady=6)
        ttk.Label(line,text='순서').pack(side='left'); self.combo(line,'direction',['가로 우선','세로 우선'],10).pack(side='left',padx=(5,8))
        ttk.Checkbutton(line,text='역순',variable=self.reverse).pack(side='left')
        ttk.Checkbutton(line,text='왕복',variable=self.pingpong).pack(side='left',padx=6)
        line = ttk.Frame(anim); line.pack(fill='x',pady=(0,6))
        ttk.Label(line,text='프레임 수').pack(side='left'); self.spin(line,'limit',0,144).pack(side='left',padx=(5,5))
        ttk.Label(line,text='0=전체',style='Muted.TLabel').pack(side='left')
        ttk.Label(line,text='최대 변(px)').pack(side='left',padx=(10,0)); self.spin(line,'max_side',0,8192,64).pack(side='left',padx=5)
        line = ttk.Frame(anim); line.pack(fill='x')
        ttk.Label(line,text='0=원본 크기 · 투명 영역 배경',style='Muted.TLabel').pack(side='left',padx=(0,8))
        self.combo(line,'background',['흰색','검정색'],7).pack(side='left')
        self.status = ttk.Label(outer,text='이미지를 선택해 주세요.',style='Muted.TLabel')
        self.status.pack(anchor='w',pady=8)
        view = ttk.Frame(outer); view.pack(fill='both',expand=True)
        view.columnconfigure(0,weight=1,uniform='preview'); view.columnconfigure(1,weight=1,uniform='preview'); view.rowconfigure(0,weight=1)
        left = ttk.LabelFrame(view,text='03  원본 · 분할 순서',padding=6); left.grid(row=0,column=0,sticky='nsew',padx=(0,6))
        right = ttk.LabelFrame(view,text='04  GIF 재생 미리보기',padding=6); right.grid(row=0,column=1,sticky='nsew',padx=(6,0))
        self.source_canvas = tk.Canvas(left,bg=PANEL,highlightthickness=0,width=1,height=1)
        self.source_canvas.pack(fill='both',expand=True)
        self.animation_canvas = tk.Canvas(right,bg=PANEL,highlightthickness=0,width=1,height=1)
        self.animation_canvas.pack(fill='both',expand=True)
        for cv in (self.source_canvas,self.animation_canvas):
            cv.bind('<Configure>',self.schedule_refresh)
        bottom = ttk.Frame(right); bottom.pack(fill='x',pady=(6,0))
        self.play_btn = ttk.Button(bottom,text='일시정지',command=self.toggle,state='disabled'); self.play_btn.pack(side='left')
        ttk.Button(bottom,text='처음부터',command=self.restart).pack(side='left',padx=5)
        self.frame_label=ttk.Label(bottom,text='—',style='Muted.TLabel'); self.frame_label.pack(side='right')
        ttk.Label(outer,text='붉은 부분은 제외 영역 · 숫자는 첫 재생 순서 · GIF는 256색 제한이 있습니다.',style='Muted.TLabel').pack(anchor='w',pady=(8,0))

    def preset(self,r,c):
        self.vars['rows'].set(str(r)); self.vars['cols'].set(str(c))

    def schedule_refresh(self,*_):
        if self.refresh_job is not None:
            self.root.after_cancel(self.refresh_job)
        self.refresh_job = self.root.after(110,self.refresh)

    def open_image(self):
        files = filedialog.askopenfilenames(
            title='같은 격자의 이미지를 선택하세요 (Ctrl 또는 Shift로 여러 장 선택)',
            filetypes=[('이미지', '*.jpg *.jpeg *.png *.webp *.bmp'), ('모든 파일', '*.*')])
        if files:
            self.paths = list(dict.fromkeys(map(Path, files)))
            self.update_list(0)

    def remove(self):
        index = self.picker.current()
        if index >= 0:
            self.paths.pop(index)
            self.update_list(min(index, len(self.paths) - 1))

    def update_list(self, index):
        count = len(self.paths)
        self.picker.configure(values=[f'{i}/{count}   {p.name}' for i, p in enumerate(self.paths, 1)],
                              state='readonly' if count else 'disabled')
        self.remove_btn.configure(state='normal' if count else 'disabled')
        self.save_btn.configure(text=f'{count}장 일괄 저장…' if count > 1 else 'GIF 저장…')
        if count:
            self.picker.current(index)
        else:
            self.picker.set('')
        self.preview_selected()

    def preview_selected(self, event=None):
        self.cancel_timer()
        self.image = self.path = self.layout = None
        self.preview_frames = []
        self.source_canvas.delete('all')
        self.animation_canvas.delete('all')
        self.play_btn.configure(state='disabled')
        self.save_btn.configure(state='disabled')
        self.frame_label.configure(text='—')
        self.path_label.configure(text='')
        if not self.paths:
            self.status.configure(text='이미지를 선택해 주세요.')
            return
        self.path = self.paths[self.picker.current()]
        try:
            self.image = load_image(self.path)
        except Exception as exc:
            self.status.configure(text=f'미리보기 실패 · {exc}'[:100])
            if len(self.paths) > 1:
                self.save_btn.configure(state='normal')
            return
        self.path_label.configure(text=f'{self.image.width}×{self.image.height}px')
        self.playing = True
        self.refresh()

    def settings(self):
        try:
            v={k:int(self.vars[k].get()) for k in ('rows','cols','outer','gutter','duration','limit','max_side')}
        except ValueError:
            raise ValueError('숫자 설정을 확인해 주세요.') from None
        if not 20<=v['duration']<=10000 or v['duration']%10:
            raise ValueError('프레임 시간은 20~10000ms, 10ms 단위입니다.')
        if not 0<=v['limit']<=144 or not 0<=v['max_side']<=8192:
            raise ValueError('프레임 수 또는 최대 크기를 확인하세요.')
        if not self.trim.get():
            v['gutter'] = 0
        if not (1 <= v['rows'] <= 12 and 1 <= v['cols'] <= 12 and
                0 <= v['outer'] <= 2000 and 0 <= v['gutter'] <= 2000 and
                v['limit'] <= v['rows'] * v['cols']):
            raise ValueError('행·열, 테두리, 간격 및 프레임 수를 확인하세요.')
        return Settings(**v, column_first=self.vars['direction'].get() == '세로 우선',
                        reverse=self.reverse.get(), pingpong=self.pingpong.get(),
                        infinite=self.vars['loop'].get() == '무한 반복',
                        background='white' if self.vars['background'].get() == '흰색' else 'black')

    def cancel_timer(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer); self.timer=None

    def refresh(self):
        if self.refresh_job is not None:
            self.root.after_cancel(self.refresh_job); self.refresh_job=None
        self.cancel_timer()
        self.gutter_spin.configure(state='normal' if self.trim.get() else 'disabled')
        if self.image is None: return
        self.preview_frames=[]
        try:
            settings = self.settings()
            self.layout, self.order = settings.plan(self.image)
            duration, max_side, bg = settings.duration, settings.max_side, settings.background
            self.preview_duration=duration
            size=output_size(self.layout.size,max_side)
            self.draw_source()
            cw,ch=self.animation_canvas.winfo_width(),self.animation_canvas.winfo_height()
            preview_size=output_size(size,max(1,min(420,max(cw-12,ch-12))))
            scale=min(1,max(1,cw-12)/preview_size[0],max(1,ch-12)/preview_size[1])
            preview_size=tuple(max(1,round(x*scale)) for x in preview_size)
            unique={i:make_frame(self.image,self.layout.boxes[i],preview_size,bg) for i in set(self.order)}
            self.preview_frames=[unique[i] for i in self.order]
            self.index=0
            self.status.configure(text=f'{self.layout.rows}×{self.layout.cols} · {len(self.order)}프레임 · {size[0]}×{size[1]}px · {len(self.order)*duration/1000:.2f}초/회 · {1000/duration:.1f} FPS' + (f' · 잔여 {self.layout.remainder[0]}/{self.layout.remainder[1]}px 제외' if any(self.layout.remainder) else ''))
            self.save_btn.configure(state='disabled' if self.busy else 'normal')
            self.play_btn.configure(state='normal',text='일시정지' if self.playing else '재생')
            self.show_frame()
            if self.playing: self.timer=self.root.after(duration,self.tick)
        except Exception as e:
            self.layout=None; self.order=[]; self.preview_frames=[]
            self.status.configure(text=f'설정 확인: {e}')
            self.source_canvas.delete('all'); self.animation_canvas.delete('all')
            self.save_btn.configure(state='normal' if len(self.paths)>1 and not self.busy else 'disabled')
            self.play_btn.configure(state='disabled')
            self.frame_label.configure(text='—')

    def draw_source(self):
        cv=self.source_canvas
        w,h=cv.winfo_width(),cv.winfo_height()
        scale=min(1,max(1,w-12)/self.image.width,max(1,h-12)/self.image.height)
        size=(max(1,round(self.image.width*scale)),max(1,round(self.image.height*scale)))
        img=self.image.resize(size,Image.Resampling.LANCZOS)
        base=Image.new('RGBA',size,'#384354'); base.alpha_composite(img)
        overlay=Image.new('RGBA',size,(215,45,50,105)); draw=ImageDraw.Draw(overlay)
        sx,sy=size[0]/self.image.width,size[1]/self.image.height
        first={i:n+1 for n,i in reversed(list(enumerate(self.order)))}
        coords=[]
        for i,(a,b,c,d) in enumerate(self.layout.boxes):
            rect=(round(a*sx),round(b*sy),max(round(a*sx),round(c*sx)-1),max(round(b*sy),round(d*sy)-1))
            draw.rectangle(rect,fill=(0,0,0,0)); coords.append(rect)
        for i,rect in enumerate(coords):
            draw.rectangle(rect,outline=(255,255,255,230),width=1)
        self.source_photo=ImageTk.PhotoImage(Image.alpha_composite(base,overlay))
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
        self.index=0; self.playing=True; self.cancel_timer(); self.show_frame()
        self.play_btn.configure(text='일시정지')
        self.timer=self.root.after(self.preview_duration,self.tick)

    def save(self):
        if self.busy or not self.paths:
            return
        try:
            settings = self.settings()
            if len(self.paths) > 1:
                self.save_batch(settings)
                return
            if self.image is None:
                return
            layout, order = settings.plan(self.image)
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
        self.picker.configure(state='disabled')
        self.remove_btn.configure(state='disabled')
        self.busy=True; self.save_btn.configure(state='disabled'); self.open_btn.configure(state='disabled')
        self.save_btn.configure(text='GIF 제작 중…')
        image=self.image
        def worker():
            try:
                result = save_gif(image, layout, order, dest, ms, size, loop, bg,
                                  lambda n, t: self.events.put(('progress', n, t)),
                                  overwrite=overwrite)
                self.events.put(('done',dest,result))
            except Exception as e: self.events.put(('error',str(e)))
        threading.Thread(target=worker,daemon=True).start()

    def save_batch(self, settings):
        folder = filedialog.askdirectory(title='GIF를 저장할 폴더 선택', initialdir=self.paths[0].parent)
        if not folder:
            return
        paths = tuple(self.paths)
        self.busy = True
        self.save_btn.configure(state='disabled')
        self.stop = threading.Event()
        self.success = self.failed = 0
        dialog = self.dialog = tk.Toplevel(self.root)
        dialog.title('GIF 일괄 저장')
        dialog.transient(self.root)
        dialog.configure(bg=BG, padx=16, pady=16)
        dialog.grab_set()
        self.summary = ttk.Label(dialog, text=f'총 {len(paths)}장')
        self.summary.pack(anchor='w')
        self.bar = ttk.Progressbar(dialog, maximum=len(paths))
        self.bar.pack(fill='x', pady=10)
        table = ttk.Frame(dialog)
        table.pack(fill='both', expand=True)
        tree = self.results = ttk.Treeview(table, columns=('src','state','detail'),
                                           show='headings', height=12)
        style = ttk.Style()
        style.configure('Treeview', background=PANEL, fieldbackground=PANEL, foreground=FG, rowheight=28)
        style.configure('Treeview.Heading', background=BG, foreground=ACCENT)
        for key, title, width in [('src','원본',220), ('state','진행 상태',130), ('detail','저장 이름 / 실패 사유',350)]:
            tree.heading(key, text=title)
            tree.column(key, width=width)
        scroll = ttk.Scrollbar(table, command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        tree.pack(fill='both', expand=True)
        for i, path in enumerate(paths):
            tree.insert('', 'end', iid=str(i), values=(path.name, '대기', ''))
        ttk.Label(dialog, text=folder, wraplength=680, style='Muted.TLabel').pack(anchor='w', pady=8)
        self.action = ttk.Button(dialog, text='현재 파일 완료 후 중지', command=self.stop_batch)
        self.action.pack(anchor='e')
        dialog.protocol('WM_DELETE_WINDOW', self.stop_batch)
        events, stop = self.events, self.stop

        def notify(index, state, detail=''):
            events.put(('batch', index, state, detail))

        def worker():
            try:
                convert(paths, folder, settings, notify, stop)
            finally:
                events.put(('finished',))

        threading.Thread(target=worker, daemon=True).start()

    def stop_batch(self):
        self.stop.set()
        self.action.configure(text='현재 파일 처리 중…', state='disabled')

    def batch_event(self, event):
        if event[0] == 'batch':
            _, index, state, detail = event
            self.results.item(str(index), values=(self.paths[index].name, state, detail))
            self.results.see(str(index))
            self.success += state == '완료'
            self.failed += state == '실패'
        done = self.success + self.failed
        total = len(self.paths)
        self.bar.configure(value=done)
        text = f'{done} / {total}장 처리   ·   성공 {self.success}   ·   실패 {self.failed}'
        if event[0] == 'finished':
            for i in range(done, total):
                self.results.set(str(i), 'state', '취소')
            text += f'   ·   취소 {total - done}'
            self.action.configure(text='닫기', state='normal', command=self.finish_batch)
            self.dialog.protocol('WM_DELETE_WINDOW', self.finish_batch)
        self.summary.configure(text=text)

    def finish_batch(self):
        self.dialog.destroy()
        self.busy = False
        self.save_btn.configure(state='normal')

    def poll(self):
        try:
            while True:
                event=self.events.get_nowait()
                if event[0] in ('batch', 'finished'):
                    self.batch_event(event)
                    continue
                if event[0]=='progress': self.save_btn.configure(text=f'제작 중 {event[1]}/{event[2]}')
                else:
                    self.picker.configure(state='readonly')
                    self.remove_btn.configure(state='normal')
                    self.busy=False; self.save_btn.configure(text='GIF 저장…',state='normal' if self.layout else 'disabled'); self.open_btn.configure(state='normal')
                    if event[0]=='done': messagebox.showinfo('GIF 저장 완료',f'{event[1]}\n\n{event[2][0]}×{event[2][1]}px')
                    else: messagebox.showerror('GIF 저장 실패',event[1])
        except queue.Empty: pass
        self.root.after(80,self.poll)

    def close(self):
        if self.busy:
            messagebox.showinfo('저장 중','GIF 저장이 끝난 뒤 종료해 주세요.'); return
        self.root.destroy()


def main():
    root=tk.Tk(); App(root); root.mainloop()


if __name__=='__main__': main()
