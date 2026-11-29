
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Literal, overload

if TYPE_CHECKING:
    from src.ascii_boxes import AsciiBoxes
    from src.column_edit import ColumnEditor


class FormattingRibbon(ttk.Frame):
    """Formatting controls for the note shown in one editor window."""

    CUSTOM_SIZE = 'Custom…'

    def __init__(self, parent, font_families, font_sizes, apply_font, apply_size,
                 bold, italic, underline, center, choose_color, choose_highlight,
                 clear_highlight, bullets, checklist):
        super().__init__(parent, padding=(8, 5))
        self.font_group = ttk.Frame(self)
        self.style_group = ttk.Frame(self)
        self.list_group = ttk.Frame(self)
        self.font_group.grid(row=0, column=0, sticky='w')
        self.style_group.grid(row=0, column=1, sticky='w', padx=(10, 0))
        self.list_group.grid(row=0, column=2, sticky='w')

        self.font_family = self.add_picker('Font', font_families, 18, apply_font)
        self.font_size = self.add_picker('Size', (*font_sizes, self.CUSTOM_SIZE), 8, apply_size)
        self.toggles = {}
        for key, label, command in (
            ('bold', 'Bold', bold),
            ('italic', 'Italic', italic),
            ('underline', 'Underline', underline),
            ('center', 'Center', center),
        ):
            selected = tk.BooleanVar(master=self)
            button = ttk.Checkbutton(self.style_group, text=label, style='Toolbutton',
                                     variable=selected, command=command)
            button.pack(side='left', padx=(0, 2))
            self.toggles[key] = (button, selected)
        self.text_color = ttk.Button(self.style_group, text='Text Color…', command=choose_color)
        self.text_color.pack(side='left', padx=(4, 0))
        self.highlight = ttk.Menubutton(self.style_group, text='Highlight')
        self.highlight_menu = tk.Menu(self.highlight, tearoff=False)
        self.highlight_menu.add_command(label='Choose Color…', command=choose_highlight)
        self.highlight_menu.add_command(label='No Highlight', command=clear_highlight)
        self.highlight.configure(menu=self.highlight_menu)
        self.highlight.pack(side='left', padx=(4, 0))
        self.list_buttons = (
            ttk.Button(self.list_group, text='Bullets', command=bullets),
            ttk.Button(self.list_group, text='Checklist', command=checklist),
        )
        for button in self.list_buttons:
            button.pack(side='left', padx=(4, 0))
        self.bind('<Configure>', self.arrange_groups)

    def add_picker(self, label, values, width, command):
        ttk.Label(self.font_group, text=label).pack(side='left', padx=(0, 5))
        picker = ttk.Combobox(self.font_group, values=values, width=width,
                              state='readonly', exportselection=False)
        picker.pack(side='left', padx=(0, 8))
        picker.bind('<<ComboboxSelected>>', lambda _event: command(picker.get()))
        return picker

    def arrange_groups(self, event):
        font_and_lists_width = self.font_group.winfo_reqwidth() + self.list_group.winfo_reqwidth() + 16
        if event.width >= font_and_lists_width + self.style_group.winfo_reqwidth() + 10:
            self.style_group.grid_configure(row=0, column=1, columnspan=1, padx=(10, 0), pady=0)
            self.list_group.grid_configure(row=0, column=2, columnspan=1, pady=0)
        else:
            self.style_group.grid_configure(row=1, column=0, columnspan=3, padx=0, pady=(4, 0))
            if event.width >= font_and_lists_width:
                self.list_group.grid_configure(row=0, column=1, columnspan=2, pady=0)
            else:
                self.list_group.grid_configure(row=2, column=0, columnspan=3, pady=(4, 0))

    def set_enabled(self, enabled):
        state = ['!disabled'] if enabled else ['disabled']
        for widget in (self.font_family, self.font_size, self.text_color, self.highlight, *self.list_buttons):
            widget.state(state)
        for button, _selected in self.toggles.values():
            button.state(state)

    def set_style(self, style):
        self.font_family.set(style['font_family'])
        self.font_size.set(style['font_size'])
        for key, value in (
            ('bold', style['bold']),
            ('italic', style['italic']),
            ('underline', style['underline']),
            ('center', style['alignment'] == 'center'),
        ):
            self.toggles[key][1].set(value)


# This class exists to create a scrollable text object
# which is just a multi-line text box with a scrollbar taped to it

class ScrollableText(tk.Frame):
    boxes: AsciiBoxes
    columns: ColumnEditor

    def __init__(self, parent, **kwargs):
        # initalize this object to have the same properties as an
        # initalized tk.Frame
        # and initialize the frame with respect to the parent tkinter object
        super().__init__(parent)
        
        # needed for proper reactive UI resizing
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        
        # pass styling arguments to the text
        wrap = kwargs.pop('wrap', 'word')
        text = tk.Text(self, **kwargs, wrap=wrap)
        self.widget = text
        text.grid(row=0, column=0, sticky='nsew') # fill available space with text
        
        # set up scrollbar to scroll the text area
        scrolly = tk.Scrollbar(self, command=text.yview)
        scrolly.grid(row=0, column=1, sticky='nse') # won't auto-expand because column isn't configured with a weight
        self.on_view_change: Callable[[], None] | None = None
        def update_scrollbar(first, last):
            scrolly.set(first, last)
            if self.on_view_change:
                self.on_view_change()
        text.config(yscrollcommand=update_scrollbar)

        # Unwrapped documents need horizontal navigation. Keep the scrollbar
        # out of the layout while wrapping is enabled so wrapped documents do
        # not lose vertical space.
        self.scrollx = tk.Scrollbar(self, orient='horizontal', command=text.xview)
        text.config(xscrollcommand=self.scrollx.set)
        self.set_wrap(wrap != 'none')

        # Optional hooks let the editor preserve application-managed embedded
        # objects that Tk itself cannot recreate through its undo stack.
        self.before_delete: Callable[[Any, Any], Any] | None = None
        self.after_delete: Callable[[Any], None] | None = None
        
        # set some functions to be that of text because the text object is the main one being interacted with
        self._delete = text.delete
        self.insert = text.insert
        self.get = text.get
        self.see = text.see
        self.dump = text.dump
        self.focus_set = text.focus_set
        self.bbox = text.bbox
        self.dlineinfo = text.dlineinfo
        self.image_create = text.image_create
        self.image_cget = text.image_cget
        self.image_configure = text.image_configure
        self.image_names = text.image_names
        self.window_create = text.window_create
        self.edit_reset = text.edit_reset
        self.edit_redo = text.edit_redo
        self.edit_separator = text.edit_separator
        self.edit_undo = text.edit_undo
        self.edit_modified = text.edit_modified
        self.index = text.index
        self.compare = text.compare
        self.mark_gravity = text.mark_gravity
        self.mark_set = text.mark_set
        self.mark_unset = text.mark_unset
        self.tag_add = text.tag_add
        self.tag_bind = text.tag_bind
        self.tag_cget = text.tag_cget
        self.tag_configure = text.tag_configure
        self.tag_delete = text.tag_delete
        self.tag_names = text.tag_names
        self.tag_nextrange = text.tag_nextrange
        self.tag_remove = text.tag_remove
        self.tag_ranges = text.tag_ranges
        self.update_idletasks = text.update_idletasks
        self.winfo_width = text.winfo_width

    def delete(self, index1, index2=None):
        delete_context = None
        if self.before_delete is not None:
            delete_context = self.before_delete(index1, index2)
        try:
            return self._delete(index1, index2)
        finally:
            if self.after_delete is not None:
                self.after_delete(delete_context)

    def set_wrap(self, enabled):
        """Enable word wrapping and show horizontal scrolling only as needed."""
        self.widget.configure(wrap='word' if enabled else 'none')
        if enabled:
            self.scrollx.grid_remove()
        else:
            self.scrollx.grid(row=1, column=0, sticky='ew')

    def configure(self, cnf=None, **kwargs) -> Any:
        """Forward configuration to the inner text widget."""
        return self.widget.configure(cnf, **kwargs)

    config = configure

    @overload
    def bind(
        self,
        sequence: str | None = None,
        func: Callable[[tk.Event[tk.Misc]], object] | None = None,
        add: Literal["", "+"] | bool | None = None,
    ) -> str: ...

    @overload
    def bind(
        self,
        sequence: str | None,
        func: str,
        add: Literal["", "+"] | bool | None = None,
    ) -> None: ...

    @overload
    def bind(
        self,
        *,
        func: str,
        add: Literal["", "+"] | bool | None = None,
    ) -> None: ...

    def bind(self, sequence=None, func=None, add=None) -> Any:
        """Bind document events on the inner text widget."""
        return self.widget.bind(sequence, func, add)

# Scrollable treeview, to add horizontal and vertical scrolling to the tree view
class ScrollableTreeView(tk.Frame):
    def __init__(self, parent, width, **kwargs):
        # initalize this object to have the same properties as an
        # initalized tk.Frame
        # and initialize the frame with respect to the parent tkinter object
        super().__init__(parent, width=width)
        
        # stops treeview from expanding the containing frame
        self.pack_propagate(False)
        self.grid_propagate(False)
        
        # needed for proper reactive UI resizing
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=1)
        
        tree = ttk.Treeview(self, **kwargs)
        tree.grid(row=0, column=1, sticky='nsew')
        self.widget = tree
        
        # set up vertical scrollbar to scroll the treeview
        scrolly = tk.Scrollbar(self, command=tree.yview)
        scrolly.grid(row=0, column=0, sticky='nsw') # won't auto-expand because column isn't configured with a weight
        tree.config(yscrollcommand=scrolly.set) # sets the scrollbar to match where the text is scrolled to
        
        # set up horizontal scrollbar to scroll the treeview
        scrollx = tk.Scrollbar(self, command=tree.xview, orient='horizontal')
        scrollx.grid(row=1, column=1, sticky='sew') # won't auto-expand because column isn't configured with a weight
        tree.config(xscrollcommand=scrollx.set) # sets the scrollbar to match where the text is scrolled to
        
        self.heading = tree.heading
        self.column = tree.column
        self.bbox = tree.bbox
        self.delete = tree.delete
        self.get_children = tree.get_children
        self.insert = tree.insert
        self.item = tree.item
        self.selection_set = tree.selection_set
        self.selection = tree.selection
        self.parent = tree.parent
        self.identify = tree.identify
        self.selection_remove = tree.selection_remove
        self.xview = tree.xview
        self.move = tree.move
        self.focus = tree.focus
        self.see = tree.see

    def configure(self, cnf=None, **kwargs) -> Any:
        """Forward configuration to the inner tree widget."""
        return self.widget.configure(cnf, **kwargs)

    config = configure

    @overload
    def bind(
        self,
        sequence: str | None = None,
        func: Callable[[tk.Event[tk.Misc]], object] | None = None,
        add: Literal["", "+"] | bool | None = None,
    ) -> str: ...

    @overload
    def bind(
        self,
        sequence: str | None,
        func: str,
        add: Literal["", "+"] | bool | None = None,
    ) -> None: ...

    @overload
    def bind(
        self,
        *,
        func: str,
        add: Literal["", "+"] | bool | None = None,
    ) -> None: ...

    def bind(self, sequence=None, func=None, add=None) -> Any:
        """Bind tree events on the inner tree widget."""
        return self.widget.bind(sequence, func, add)
