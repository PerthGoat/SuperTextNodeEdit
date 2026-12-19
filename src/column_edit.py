"""Rectangular selection and multiple line cursors for a Tk Text widget."""
import tkinter as tk
from tkinter import font


class ColumnEditor:
    def __init__(self, text, root):
        self.text = text
        self.rectangle = None
        self.anchor = None
        self.mode = False
        self.carets = []
        self.after_id = None
        self.tag = 'supertext_columns'
        text.tag_configure(self.tag, background='#c7e1ff', underline=True)
        binding = f'ColumnEditor:{text}'
        text.bindtags((binding,) + text.bindtags())
        # Class bindings live on the Tk interpreter, beyond the text widget.
        self.root = root
        self.binding = binding
        self.commands = {
            sequence: root.bind_class(binding, sequence, callback)
            for sequence, callback in (
                ('<Alt-Button-1>', self.begin), ('<Alt-B1-Motion>', self.drag),
                ('<Alt-ButtonRelease-1>', lambda e: 'break'),
                ('<Button-1>', self.click), ('<B1-Motion>', self.motion),
                ('<KeyPress>', self.key), ('<<Paste>>', self.paste),
                ('<<Copy>>', self.copy), ('<<Cut>>', self.cut),
            )
        }

    def destroy(self):
        if self.after_id:
            self.text.after_cancel(self.after_id)
            self.after_id = None
        for sequence, command in self.commands.items():
            self.root.unbind_class(self.binding, sequence)
            # Tkinter 3.15 removes the callback during unbind_class.
            # Older versions leave it registered on the root interpreter.
            if self.root.tk.call('info', 'commands', command):
                self.root.deletecommand(command)
        self.commands.clear()

    def clear(self):
        self.rectangle = None
        self.anchor = None
        for caret in self.carets:
            caret.destroy()
        self.carets.clear()
        self.text.tag_remove(self.tag, '1.0', 'end')

    def schedule(self):
        if self.rectangle is not None and self.after_id is None:
            self.after_id = self.text.after_idle(self.refresh)

    def refresh(self):
        self.after_id = None
        if self.rectangle is not None:
            self.paint()

    def position(self, event):
        row, column = map(int, self.text.index(f'@{event.x},{event.y}').split('.'))
        end = self.text.bbox(f'{row}.end')
        if end and event.x > end[0]:
            cell = max(1, font.Font(font=self.text.cget('font')).measure('0'))
            column += round((event.x - end[0]) / cell)
        return row, column

    def begin(self, event):
        if self.text.cget('state') == 'disabled':
            return 'break'
        self.text.focus_set()
        self.anchor = self.position(event)
        self.rectangle = (*self.anchor, *self.anchor)
        self.paint()
        return 'break'

    def click(self, event):
        if self.mode:
            return self.begin(event)
        self.clear()

    def motion(self, event):
        if self.mode:
            return self.drag(event)

    def drag(self, event):
        if self.anchor:
            row, col = self.position(event)
            self.rectangle = (*self.anchor, row, col)
            self.paint()
            self.text.see(f'{row}.{col}')
        return 'break'

    def bounds(self):
        rectangle = self.rectangle
        assert rectangle is not None
        row1, col1, row2, col2 = rectangle
        return min(row1, row2), max(row1, row2), min(col1, col2), max(col1, col2)

    def paint(self):
        for caret in self.carets:
            caret.destroy()
        self.carets.clear()
        self.text.tag_remove('sel', '1.0', 'end')
        self.text.tag_remove(self.tag, '1.0', 'end')
        top, bottom, left, right = self.bounds()
        cell = None
        for row in range(top, bottom + 1):
            self.text.tag_add(self.tag, f'{row}.{left}', f'{row}.{max(right, left + 1)}')
            if left == right:
                length = int(self.text.index(f'{row}.end').split('.')[1])
                bbox = self.text.bbox(f'{row}.{left}')
                if bbox:
                    if cell is None:
                        cell = max(1, font.Font(font=self.text.cget('font')).measure('0'))
                    caret = tk.Frame(self.text, background='#1665ae', width=2, height=bbox[3])
                    caret.place(x=bbox[0] + max(0, left - length) * cell, y=bbox[1])
                    self.carets.append(caret)
        self.text.mark_set('insert', f'{top}.{left}')

    def selected_text(self):
        top, bottom, left, right = self.bounds()
        return '\n'.join(self.text.get(f'{row}.{left}', f'{row}.{right}')
                         for row in range(top, bottom + 1))

    def replace(self, value, erase=None):
        top, bottom, left, right = self.bounds()
        values = value.replace('\r\n', '\n').replace('\r', '\n').split('\n')
        if erase == 'back' and left == right:
            if not left:
                return 'break'
            left -= 1
        if erase == 'delete' and left == right:
            right += 1
        self.text.edit_separator()
        self.text.configure(autoseparators=False)
        try:
            for row in range(bottom, top - 1, -1):
                content = values[(row - top) % len(values)]
                length = int(self.text.index(f'{row}.end').split('.')[1])
                self.text.delete(f'{row}.{left}', f'{row}.{right}')
                if content:
                    self.text.insert(f'{row}.{left}', ' ' * max(0, left - length) + content)
        finally:
            self.text.configure(autoseparators=True)
            self.text.edit_separator()
        column = left + len(values[0])
        self.rectangle = (top, column, bottom, column)
        self.paint()
        return 'break'

    def copy(self, event=None):
        if self.rectangle is None:
            return None
        self.text.clipboard_clear()
        self.text.clipboard_append(self.selected_text())
        return 'break'

    def cut(self, event=None):
        if self.rectangle is None:
            return None
        self.copy()
        return self.replace('')

    def paste(self, event=None):
        if self.rectangle is None:
            return None
        try:
            return self.replace(self.text.clipboard_get())
        except tk.TclError:
            return 'break'

    def key(self, event):
        if self.rectangle is None:
            return None
        if event.keysym == 'Escape':
            self.clear()
            return 'break'
        if event.state & (0x4 | 0x8 | 0x20000):
            action = {'c': self.copy, 'x': self.cut, 'v': self.paste}.get(event.keysym.lower())
            if action:
                return action()
            if event.keysym.lower() in ('z', 'y'):
                self.clear()
            return None
        if event.keysym in ('BackSpace', 'Delete'):
            return self.replace('', 'back' if event.keysym == 'BackSpace' else 'delete')
        if event.keysym == 'Tab':
            return self.replace('\t')
        if event.char and event.char.isprintable():
            return self.replace(event.char)
        if event.keysym not in ('Alt_L', 'Alt_R', 'Shift_L', 'Shift_R'):
            self.clear()
        return None
