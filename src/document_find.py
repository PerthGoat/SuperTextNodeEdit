"""Modeless, literal search in the current editor, including unsaved text."""
import tkinter as tk
from tkinter import ttk


class DocumentFind:
    def __init__(self, parent, targets):
        self.targets = targets
        self.popup = tk.Toplevel(parent)
        self.popup.title('Find in Document')
        self.popup.transient(parent)
        self.popup.resizable(False, False)
        self.query = tk.StringVar()
        self.match_case = tk.BooleanVar()
        self.status = tk.StringVar(value='Enter text to find')
        self.matches = []
        self.current = -1
        self.highlighted = []
        self.after_id = None
        content = ttk.Frame(self.popup, padding=12)
        content.pack(fill='both', expand=True)
        ttk.Label(content, text='Find:').grid(row=0, column=0, padx=(0, 6))
        self.entry = ttk.Entry(content, textvariable=self.query, width=36)
        self.entry.grid(row=0, column=1, columnspan=3, sticky='ew')
        ttk.Checkbutton(content, text='Match case', variable=self.match_case,
                        command=self.refresh).grid(row=1, column=1, sticky='w')
        ttk.Button(content, text='Previous', command=lambda: self.step(-1)).grid(row=2, column=1)
        ttk.Button(content, text='Next', command=self.step).grid(row=2, column=2)
        ttk.Button(content, text='Close', command=self.close).grid(row=2, column=3)
        ttk.Label(content, textvariable=self.status).grid(row=3, column=1, columnspan=3, sticky='w', pady=(8, 0))
        self.query_trace = self.query.trace_add('write', self.schedule)
        self.popup.bind('<Return>', lambda e: self.step())
        self.popup.bind('<Shift-Return>', lambda e: self.step(-1))
        self.popup.bind('<Escape>', lambda e: self.close())
        self.popup.protocol('WM_DELETE_WINDOW', self.close)
        self.entry.focus_set()

    def exists(self):
        return bool(self.popup.winfo_exists())

    def clear_highlights(self):
        for text in self.highlighted:
            if text.winfo_exists():
                text.tag_remove('find_all', '1.0', 'end')
                text.tag_remove('find_current', '1.0', 'end')
        self.highlighted.clear()

    def schedule(self, *args):
        if self.after_id:
            self.popup.after_cancel(self.after_id)
        self.after_id = self.popup.after(100, self.refresh)

    def refresh(self):
        if self.after_id:
            self.popup.after_cancel(self.after_id)
        self.after_id = None
        self.clear_highlights()
        self.matches.clear()
        self.current = -1
        query = self.query.get()
        if not query:
            self.status.set('Enter text to find')
            return
        for text in self.targets():
            text.tag_configure('find_all', background='#ffe79a')
            text.tag_configure('find_current', background='#ffb55a', foreground='black')
            self.highlighted.append(text)
            count = tk.IntVar(master=text)
            index = '1.0'
            while True:
                found = text.search(query, index, stopindex='end-1c',
                                    nocase=not self.match_case.get(), count=count)
                if not found or count.get() == 0:
                    break
                end = text.index(f'{found}+{count.get()}c')
                self.matches.append((text, found, end))
                text.tag_add('find_all', found, end)
                index = end
        if self.matches:
            self.step()
        else:
            self.status.set('No matches')

    def step(self, delta=1):
        if self.after_id:
            self.popup.after_cancel(self.after_id)
            self.refresh()
            return 'break'
        if self.matches:
            for text in self.highlighted:
                if text.winfo_exists():
                    text.tag_remove('find_current', '1.0', 'end')
            self.current = (self.current + delta) % len(self.matches)
            text, start, end = self.matches[self.current]
            if not text.winfo_exists():
                self.refresh()
                return 'break'
            text.tag_add('find_current', start, end)
            text.tag_raise('find_current')
            text.mark_set('insert', start)
            text.see(start)
            self.status.set(f'{self.current + 1} of {len(self.matches)} matches')
        return 'break'

    def close(self):
        self.query.trace_remove('write', self.query_trace)
        if self.after_id:
            self.popup.after_cancel(self.after_id)
        self.after_id = None
        self.clear_highlights()
        self.matches.clear()
        self.popup.destroy()
