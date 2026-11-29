"""Editable ASCII-bordered floating boxes with text flowing beside them."""
import json
import tkinter as tk
from tkinter import font


class AsciiBoxes:
    def __init__(self, text, changed):
        self.text = text
        self.changed = changed
        self.boxes = {}
        self.after_id = None
        text.bind('<Configure>', self.schedule, add='+')
        text.bind('<KeyRelease>', self.schedule, add='+')
        text.bind('<Destroy>', self.destroy, add='+')

    def create(self, index, content='', width=24, height=5, side='left'):
        width = max(8, min(80, int(width)))
        height = max(2, min(30, int(height)))
        side = 'right' if side == 'right' else 'left'
        anchor = tk.Frame(self.text, width=1, height=1)
        self.text.window_create(index, window=anchor)
        name = str(anchor)
        tag = 'ascii_box_' + name.rsplit('.', 1)[-1]
        frame = tk.Frame(self.text, background='white')
        boxfont = font.Font(self.text, family='Consolas', size=11)
        border = '+' + '-' * (width + 2) + '+'
        tk.Label(frame, text=border, font=boxfont, borderwidth=0, padx=0, pady=0,
                 background='white').grid(row=0, column=0, columnspan=3)
        editor = tk.Text(frame, width=width, height=height, wrap='word', font=boxfont,
                         borderwidth=0, highlightthickness=0, undo=True, padx=0, pady=0)
        editor.grid(row=1, column=1)
        line_height = boxfont.metrics('linespace')
        for column in (0, 2):
            edge = tk.Canvas(frame, width=boxfont.measure('| '), height=height * line_height,
                             background='white', highlightthickness=0)
            edge.grid(row=1, column=column, sticky='ns')
            for row in range(height):
                edge.create_text(0, row * line_height, text='|', font=boxfont, anchor='nw')
        tk.Label(frame, text=border, font=boxfont, borderwidth=0, padx=0, pady=0,
                 background='white').grid(row=2, column=0, columnspan=3)
        editor.insert('1.0', content)
        editor.edit_modified(False)
        box = dict(anchor=anchor, frame=frame, editor=editor, width=width,
                   height=height, side=side, tag=tag, font=boxfont)
        self.boxes[name] = box

        def modified(event):
            if editor.edit_modified():
                editor.edit_modified(False)
                self.changed()
        editor.bind('<<Modified>>', modified)
        editor.bind('<Escape>', lambda e: self.text.focus_set())
        self.schedule()
        return name

    def serialize(self, name):
        box = self.boxes[name]
        return json.dumps(dict(text=box['editor'].get('1.0', 'end-1c'), width=box['width'],
                               height=box['height'], side=box['side']),
                          ensure_ascii=True, separators=(',', ':')).encode('utf-8').hex()

    @staticmethod
    def decode(encoded):
        value = json.loads(bytes.fromhex(encoded).decode('utf-8'))
        if not isinstance(value, dict) or not isinstance(value.get('text'), str):
            raise ValueError('Invalid ASCII box text')
        int(value['width'])
        int(value['height'])
        if value['side'] not in ('left', 'right'):
            raise ValueError('Invalid ASCII box position')
        return value

    def load(self, index, encoded):
        value = self.decode(encoded)
        return self.create(index, value['text'], value['width'], value['height'], value['side'])

    def schedule(self, event=None):
        if self.after_id is None and self.text.winfo_exists():
            self.after_id = self.text.after_idle(self.layout)

    def layout(self):
        self.after_id = None
        live = set(self.text.window_names())
        for name, box in list(self.boxes.items()):
            if name not in live:
                box['frame'].destroy()
                box['anchor'].destroy()
                self.text.tag_delete(box['tag'])
                self.boxes.pop(name)
                continue
            position = self.text.index(name)
            bbox = self.text.bbox(position)
            if not bbox:
                box['frame'].place_forget()
                continue
            frame = box['frame']
            width, height = frame.winfo_reqwidth(), frame.winfo_reqheight()
            # Reserve a band of display lines beside the floating box. Tk
            # handles word wrapping and rich text within that band normally.
            y = bbox[1]
            end = self.text.index(f'@{self.text.winfo_width()-8},{y + height}')
            end = self.text.index(f'{end} display lineend +1c')
            start = self.text.index(f'{position} linestart')
            margin = width + 14
            self.text.tag_configure(box['tag'],
                                    lmargin1=margin if box['side'] == 'left' else 0,
                                    lmargin2=margin if box['side'] == 'left' else 0,
                                    rmargin=margin if box['side'] == 'right' else 0)
            ranges = tuple(str(i) for i in self.text.tag_ranges(box['tag']))
            if ranges != (start, end):
                self.text.tag_remove(box['tag'], '1.0', 'end')
                self.text.tag_add(box['tag'], start, end)
                if self.after_id is None:
                    self.after_id = self.text.after(20, self.layout)
            x = 5 if box['side'] == 'left' else max(5, self.text.winfo_width() - width - 22)
            frame.place(x=x, y=y)
            frame.lift()

    def clear(self):
        for box in self.boxes.values():
            box['frame'].destroy()
            box['anchor'].destroy()
            self.text.tag_delete(box['tag'])
        self.boxes.clear()

    def destroy(self, event=None):
        if event is not None and event.widget is not self.text:
            return
        if self.after_id:
            self.text.after_cancel(self.after_id)
            self.after_id = None
