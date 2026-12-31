"""Edit a private copy of source-pixel rectangles before applying a file override."""
import tkinter as tk
from tkinter import simpledialog, ttk

from PIL import Image, ImageTk

from gif_grid import Collage


def check_box(size, boxes, box, index=None):
    x, y, r, b = box
    if not (0 <= x < r <= size[0] and 0 <= y < b <= size[1]):
        raise ValueError('원본 안에서 폭과 높이를 1px 이상으로 지정하세요.')
    if index is None and len(boxes) >= 144:
        raise ValueError('영역은 144개까지 추가할 수 있습니다.')
    for i, (left, top, right, bottom) in enumerate(boxes):
        if i != index and x < right and left < r and y < bottom and top < b:
            raise ValueError(f'{i+1}번 영역과 겹칩니다. 경계를 조정하세요.')


class CollageEditor(simpledialog.Dialog):
    def __init__(self, parent, image, collage):
        self.image = image
        self.boxes = list(collage.boxes) if collage and collage.source_size == image.size else []
        self.selected = 0 if self.boxes else None
        self.history = []
        self.anchor = None
        super().__init__(parent, '콜라주 영역 편집')

    def destroy(self):
        super().destroy()
        # Child widgets can keep the dialog alive until a worker triggers GC.
        self.fields.clear()
        self.photo = None

    def body(self, master):
        self.configure(bg='#141a24')
        master.configure(bg='#141a24')
        bar = ttk.Frame(master)
        bar.pack(fill='x', pady=4)
        self.choice = ttk.Combobox(bar, width=8, state='readonly')
        self.choice.pack(side='left')
        self.choice.bind('<<ComboboxSelected>>', lambda _: self.select(self.choice.current()))
        for label, action in [('영역 추가', lambda: self.select(None)),
                              ('선택 삭제', self.delete), ('실행 취소', self.undo)]:
            ttk.Button(bar, text=label, command=action, width=-1).pack(side='left', padx=4)
        self.bind('<Control-z>', lambda _: self.undo())
        w = min(940, self.winfo_screenwidth()-90)
        h = max(120, min(560, self.winfo_screenheight()-300))
        self.scale = min(w/self.image.width, h/self.image.height, 4)
        size = tuple(max(1, round(v*self.scale)) for v in self.image.size)
        self.sx, self.sy = (n/d for n, d in zip(size, self.image.size))
        self.photo = ImageTk.PhotoImage(self.image.resize(size, Image.Resampling.LANCZOS), master=self)
        self.canvas = tk.Canvas(master, width=size[0], height=size[1], highlightthickness=0,
                                background='#364050', cursor='crosshair')
        self.canvas.pack()
        self.canvas.create_image(0, 0, image=self.photo, anchor='nw')
        self.canvas.bind('<ButtonPress-1>', self.begin)
        self.canvas.bind('<B1-Motion>', self.drag)
        self.canvas.bind('<ButtonRelease-1>', self.finish)
        row = ttk.Frame(master)
        row.pack(pady=5)
        self.fields = []
        for i, name in enumerate(('왼쪽', '위', '폭', '높이')):
            ttk.Label(row, text=name).pack(side='left', padx=4)
            var = tk.StringVar(self)
            low = int(i >= 2)
            high = self.image.size[i % 2] - 1 + low
            ttk.Spinbox(row, textvariable=var, width=6, from_=low, to=high).pack(side='left')
            self.fields.append(var)
        ttk.Button(row, text='좌표 반영', width=-1, command=self.enter).pack(side='left', padx=6)
        self.note = ttk.Label(master, foreground='#ffce71')
        self.note.pack()
        self.select(self.selected)
        return self.canvas

    def buttonbox(self):
        bar = ttk.Frame(self, padding=6)
        bar.pack(fill='x')
        ttk.Button(bar, text='편집 완료', command=self.ok).pack(side='right')
        ttk.Button(bar, text='취소', command=self.cancel).pack(side='right', padx=5)
        self.bind('<Escape>', self.cancel)
        self.bind('<Return>', lambda _: self.enter())

    def select(self, index):
        self.selected = index
        self.choice['values'] = [f'{i+1}번' for i in range(len(self.boxes))]
        if index is None:
            self.choice.set('추가')
            values = ('',)*4
            hint = '사진의 한 모서리에서 반대 모서리까지 드래그하세요.'
        else:
            self.choice.current(index)
            x, y, r, b = self.boxes[index]
            values = x, y, r-x, b-y
            hint = '내부를 끌어 이동하거나 모서리와 변을 끌어 크기를 조정하세요.'
        self.saved = tuple(map(str, values))
        for field, value in zip(self.fields, self.saved):
            field.set(value)
        self.note.configure(text=hint)
        self.draw()

    def coords(self, box):
        x, y, r, b = box
        return x*self.sx, y*self.sy, r*self.sx, b*self.sy

    def draw(self):
        self.canvas.delete('boxes')
        for i, box in enumerate(self.boxes):
            x, y, r, b = self.coords(box)
            color = '#ffdc46' if i == self.selected else '#50f5ff'
            self.canvas.create_rectangle(x, y, r-1, b-1, outline='#101824', width=4, tags='boxes')
            self.canvas.create_rectangle(x, y, r-1, b-1, outline=color, width=2, tags='boxes')
            self.canvas.create_rectangle(x+2, y+2, x+28, y+22, fill='#101824', outline='', tags='boxes')
            self.canvas.create_text(x+4, y+3, text=str(i+1), fill=color, anchor='nw', tags='boxes')
            if i == self.selected:
                for u in (x, r):
                    for v in (y, b):
                        self.canvas.create_rectangle(u-4, v-4, u+4, v+4, fill=color, tags='boxes')

    def remember(self):
        self.history.append((self.boxes.copy(), self.selected))

    def undo(self):
        if self.history:
            self.boxes, selected = self.history.pop()
            self.select(selected)

    def delete(self):
        if self.selected is not None:
            self.remember()
            del self.boxes[self.selected]
            self.select(min(self.selected, len(self.boxes)-1) if self.boxes else None)

    def commit(self, box):
        try:
            check_box(self.image.size, self.boxes, box, self.selected)
        except ValueError as exc:
            self.note.configure(text=str(exc))
            return False
        self.remember()
        i = self.selected
        if i is None:
            i = len(self.boxes)
            self.boxes.append(box)
        else:
            self.boxes[i] = box
        self.select(i)
        return True

    def enter(self):
        try:
            x, y, w, h = (int(f.get()) for f in self.fields)
        except ValueError:
            self.note.configure(text='좌표와 크기를 정수로 입력하세요.')
            return False
        return self.commit((x, y, x+w, y+h))

    def point(self, event):
        return (max(0, min(self.image.width, round(event.x/self.sx))),
                max(0, min(self.image.height, round(event.y/self.sy))))

    def begin(self, event):
        self.anchor = self.point(event)
        self.edges = ()
        if self.selected is None:
            return
        x, y = event.x, event.y
        for i in [self.selected] + [j for j in range(len(self.boxes)) if j != self.selected]:
            l, t, r, b = self.coords(self.boxes[i])
            if l-4 <= x <= r+4 and t-4 <= y <= b+4:
                self.select(i)
                self.edges = tuple(j for j, d in enumerate((x-l, y-t, x-r, y-b)) if abs(d) <= 4)
                return
        self.select(None)

    def proposed(self, event):
        x, y = self.anchor
        u, v = self.point(event)
        if self.selected is None:
            return min(x, u), min(y, v), max(x, u), max(y, v)
        values = list(self.boxes[self.selected])
        for i in self.edges or range(4):
            values[i] += (u-x) if i % 2 == 0 else (v-y)
        return tuple(values)

    def drag(self, event):
        if self.anchor is not None:
            self.canvas.delete('draft')
            self.canvas.create_rectangle(*self.coords(self.proposed(event)), outline='#ff954f',
                                         width=3, dash=(5, 3), tags='draft')

    def finish(self, event):
        self.canvas.delete('draft')
        if self.anchor is not None and self.point(event) != self.anchor:
            self.commit(self.proposed(event))
        self.anchor = None

    def validate(self):
        if tuple(f.get() for f in self.fields) != self.saved and not self.enter():
            return False
        if not self.boxes:
            self.note.configure(text='영역을 한 개 이상 지정하세요.')
            return False
        self.result = Collage(self.image.size, tuple(sorted(self.boxes, key=lambda b: (b[1], b[0]))))
        return True
