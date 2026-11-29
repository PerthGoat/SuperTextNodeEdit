# GUI utilities
# Tkinter
# Chosen because Tkinter is shipped standard with Python and does not require GTK
# or anything complex to get it running
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, font, simpledialog, ttk

# threading
# used for action queue
from dataclasses import dataclass, field
import queue
import datetime

# IO utilities
# these handle parsing, renaming, removing, and moving the various node/file trees
import io
import html
import json
import os
import glob
import hashlib
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import unicodedata
from pathlib import Path

import configparser
import re
from typing import Any, cast, TypeGuard

# PIL functions used for grabbing the clipboard in a cross-platform way
from PIL import Image, ImageTk, ImageGrab

# user defined functions
# scrollable textboxes
from src.uicomponents import FormattingRibbon, ScrollableText, ScrollableTreeView
# RTF parsing
from src.RTFParser import RTFParseError, RTFParser
from src.search_index import NoteSearchIndex
from src.attachments import Attachment, atomic_write, allow_current_user, BLOB_NAME
from src.column_edit import ColumnEditor
from src.document_find import DocumentFind
from src.ascii_boxes import AsciiBoxes
from src.archive_store import (
    ArchiveConflictError,
    ArchiveError,
    ArchiveSearchResult,
    NoteArchiveStore,
)

# for image copying
from src.os_specific import Clipboard

# for helper functions
from src.helperfunctions import *

BASE_CONFIG_CONST : str = r'''; config file for rtf tree program
[constants]
RTF_HEADER={\rtf1\ansi\pard {\fonttbl\f0\fswiss Consolas;}\f0 
nodeDir=nodes/
'''

# Keep the picker deliberately font-agnostic: the editor's configured font is
# used where possible, while Tk/font fallback handles characters it lacks.
# CP437 is included because "extended ASCII" commonly refers to its graphical
# characters; Latin-1 provides the accented letters used by ISO-8859-1.
SPECIAL_CHARACTER_GROUPS = (
    ('Common', tuple('©®™°•·…–—§¶†‡№')),
    ('Checkmarks', tuple('✓✔☑✅✕✖✗✘☐☒')),
    ('Arrows', tuple('←↑→↓↔↕↖↗↘↙⇐⇑⇒⇓⇔')),
    ('Math', tuple('±×÷≠≈≤≥∞√∑∏∫∂∆∇∈∉∩∪∧∨⊂⊃⊆⊇')),
    ('Currency', tuple('¢£¤¥€₩₹₽₺₫₴₦₱₪฿')),
    ('Punctuation', tuple('¡¿«»‹›“”‘’‚„‰′″※')),
    ('Greek', tuple('ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩαβγδεζηθικλμνξοπρστυφχψω')),
    (
        'Latin-1',
        tuple(
            character
            for character in map(chr, range(0xA1, 0x100))
            if character.isprintable() and not character.isspace()
        ),
    ),
    (
        'Extended ASCII (CP437)',
        tuple(
            character
            for character in bytes(range(0x80, 0x100)).decode('cp437')
            if character.isprintable() and not character.isspace()
        ),
    ),
)
RECENT_SYMBOL_LIMIT = 12

@dataclass(order=True)
class PrioritizedItem:
    priority: int
    item: Any=field(compare=False)
    descr: str=field(compare=False)

TextStyle = dict[str, Any]
StyleRun = tuple[str, str, TextStyle]

@dataclass
class FormattingHistoryEntry:
    """The styles changed by one user-visible formatting command."""
    start: str
    finish: str
    before: list[StyleRun]
    after: list[StyleRun]
    text_digest: bytes
    baseline_hash: str
    modified_before: bool
    modified_after: bool

@dataclass
class HorizontalRuleHistoryEntry:
    """Horizontal rules destroyed by one text deletion."""
    rule_indices: list[str]
    text_before: bytes
    text_after: bytes
    baseline_hash: str
    modified_before: bool
    modified_after: bool

CustomHistoryEntry = FormattingHistoryEntry | HorizontalRuleHistoryEntry

@dataclass
class NodeTreeView:
    pane: ttk.PanedWindow
    tree: ScrollableTreeView
    note_tabs: ttk.Notebook
    ribbon: FormattingRibbon
    root_path: str = ''
    documents_by_path: dict = field(default_factory=dict)
    needs_refresh: bool = False

@dataclass
class OpenDocument:
    """Editor and document-specific state for an open note."""
    tab_id: str
    text: Any
    path: str = ''
    relative_path: str = ''
    tkinter_imagelist: list = field(default_factory=list)
    embedded_images: dict = field(default_factory=dict)
    embedded_files: dict = field(default_factory=dict)
    horizontal_rules: dict = field(default_factory=dict)
    font_table: dict = field(default_factory=lambda: {0: "Consolas"})
    color_table: dict = field(default_factory=lambda: {0: None})
    style_tags: dict = field(default_factory=dict)
    style_tag_names: dict = field(default_factory=dict)
    style_tag_counter: int = 0
    hyperlink_tags: dict = field(default_factory=dict)
    hyperlink_tag_counter: int = 0
    typing_style: dict = field(default_factory=lambda: {
        "font_family": "Consolas",
        "font_size": 12,
        "color": None,
        "highlight": None,
        "bold": False,
        "italic": False,
        "underline": False,
        "alignment": "left",
    })
    current_text_cursor: str = 'xterm'
    image_resize_state: Any = None
    wrap_text: bool = True
    dirty: bool = False
    loading: bool = False
    content_hash: str = ''
    formatting_undo_stack: list[CustomHistoryEntry] = field(default_factory=list)
    formatting_redo_stack: list[CustomHistoryEntry] = field(default_factory=list)
    window: tk.Toplevel | None = None
    ribbon: FormattingRibbon | None = None
    tree_view: NodeTreeView | None = None

# this is the meat of the program, that joins together the uicomponents, RTF parser, and INI config into one functional UI and software
class RTFWindow:
    ACTION_QUEUE_POLL_MS = 50
    TREE_SINGLE_CLICK_DELAY_MS = 400
    FORMAT_TAG_PREFIX = "rtf_style_"
    ALIGNMENT_TAG_PREFIX = "rtf_alignment_"
    TABLE_TAG_PREFIX = "rtf_table_"
    HYPERLINK_TAG_PREFIX = "rtf_hyperlink_"
    DEFAULT_FONT_FAMILY = "Consolas"
    DEFAULT_FONT_SIZE = 12
    FONT_SIZES = (6, 8, 9, 10, 11, 12, 14, 16, 18, 20, 24, 28, 32, 36, 48, 72, 96)
    DEFAULT_TEXT_COLOR = None
    BULLET = '•'
    UNCHECKED_BOX = '☐'
    CHECKED_BOX = '☑'
    TEXT_CURSOR = 'xterm'
    HYPERLINK_CURSOR = 'hand2'
    FORMAT_PAINTER_CURSOR = 'crosshair'
    IMAGE_RESIZE_HANDLE_SIZE = 8
    IMAGE_RESIZE_MIN_SIZE = 8
    TABLE_MIN_CELL_WIDTH = 48
    TABLE_COLUMN_GAP = 24
    HORIZONTAL_RULE_HEIGHT = 9
    HORIZONTAL_RULE_COLOR = "#737373"

    def __init__(self, configFile='rtfjournal.ini', start_mainloop=True, start_worker=True):
        self.start_mainloop = start_mainloop
        self.start_worker = start_worker
        self.is_macos = sys.platform == 'darwin'
        self.primary_modifier = 'Command' if self.is_macos else 'Control'
        self.primary_accelerator = 'Command' if self.is_macos else 'Ctrl'
        self.alternate_modifier = 'Option' if self.is_macos else 'Alt'
        self.alternate_accelerator = 'Option' if self.is_macos else 'Alt'
        
        self.configFile = os.path.abspath(os.path.normpath(configFile))

        # make sure a config file exists, and if not, create a base one
        if not os.path.exists(self.configFile):
            with open(self.configFile, 'w', encoding='utf-8') as fi:
                fi.write(BASE_CONFIG_CONST)

        if not os.path.isfile(self.configFile):
            messagebox.showerror('FAILOUT', 'FAILOUT: CONFIGFILE IS NOT A FILE!')

        config_dict = configparser.ConfigParser(interpolation=None)
        config_dict.read(self.configFile, encoding='utf-8')
        self.config_dict = config_dict
        constants = config_dict['constants']
        self.RTF_HEADER = constants['RTF_HEADER'] + ' '
        self.default_node_dir = os.path.abspath(constants['nodeDir'])
        self.legacy_notebook_dir = os.path.abspath(
            constants.get('legacy_node_dir', self.default_node_dir)
        )
        self.notebook_generation = 0
        self.setActiveNotebook(self.default_node_dir)
        self.openFile = '' # holds the currently open file for easy saving etc.
        self.tkinter_imagelist = [] # tkinter has a garbage collector bug where images need to be kept in a list to prevent them being garbage collected
        self.embedded_images = {}
        self.embedded_files = {}
        self.horizontal_rules = {}
        self.attachment_tempdir = tempfile.TemporaryDirectory(prefix='supertext-attachments-')
        allow_current_user(self.attachment_tempdir.name)
        self.image_resize_state = None
        self.current_text_cursor = self.TEXT_CURSOR

        # 1 pixel = 15 twips
        self.rtf_img_factor = 15

        self.font_table = {0: self.DEFAULT_FONT_FAMILY}
        self.color_table = {0: self.DEFAULT_TEXT_COLOR}
        self.style_tags = {}
        self.style_tag_names = {}
        self.style_tag_counter = 0
        self.hyperlink_tags = {}
        self.hyperlink_tag_counter = 0
        self.typing_style = self.defaultTextStyle()
        self.format_painter_style = None
        self.format_painter_document = None
        self.format_painter_source_selection = None
        self.toolbar_style_after_id = None
        self.center_layout_after_id = None
        self.table_layout_after_id = None
        self.horizontal_rule_layout_after_id = None

        # track if a UI popup is open or not to prevent spawning multiple windows
        self.UI_popup = None
        self.search_popup = None
        self.document_find = None
        self._attachment_after_id = None
        self.search_generation = 0
        self.search_results = {}
        self.archive_popup = None
        self.archive_generation = 0
        self.archive_results = {}
        self.rename_entry = None
        self.move_source_node = None
        self.tree_single_click_after_id = None
        self.node_preview_press = None
        self.open_documents = {}
        self.active_document = None
        self.tree_views = {}
        self.active_tree_view: NodeTreeView
        self.selected_node = ''
        
        # set up OS specific clipboard for copying images
        self.clip = Clipboard()
        
        # a queue to balance different types of actions
        # has priorities, which is nice
        # 0 = highest priority
        self.actionQueue = queue.PriorityQueue()
        self._queue_after_id = None

        # create main user interface window
        self.createTkinterWindow()
    
    # main user interface
    def createTkinterWindow(self):
        self.window = tk.Tk()
        self.updateNotebookTitle()
        width = min(1200, self.window.winfo_screenwidth() - 40)
        height = min(650, self.window.winfo_screenheight() - 140)
        self.window.geometry(f'{width}x{height}')
        self.window.grid_columnconfigure(1, weight=1) # for responsive-resize
        self.window.grid_rowconfigure(0, weight=1) # for responsive-resize
        original_destroy = self.window.destroy
        def destroyWindow():
            if self.document_find is not None and self.document_find.exists():
                self.document_find.close()
            self.cancelPendingNodePreview()
            self.cancelScheduledToolbarStyleUpdate()
            self.cancelScheduledCenteredTextLayoutRefresh()
            self.cancelScheduledTableLayoutRefresh()
            self.cancelScheduledHorizontalRuleLayoutRefresh()
            for after_id in (self._queue_after_id, self._attachment_after_id):
                if after_id:
                    self.window.after_cancel(after_id)
            for document in self.open_documents.values():
                document.text.columns.destroy()
            self.attachment_tempdir.cleanup()
            original_destroy()
        self.window.destroy = destroyWindow
        self.window.bind('<Destroy>', self.cancelScheduledCenteredTextLayoutRefresh, add='+')
        self.window.bind('<FocusIn>', self.activateMainEditor, add='+')
        self.window.protocol('WM_DELETE_WINDOW', self.closeWindow)
        
        self.tkinter_font = font.Font(family='Consolas', size=12)

        available_fonts = sorted(set(font.families()))
        preferred_fonts = [
            "Consolas",
            "Arial",
            "Calibri",
            "Times New Roman",
            "Courier New",
            "Verdana",
        ]
        font_values = preferred_fonts + [
            family for family in available_fonts if family not in preferred_fonts
        ]

        self.font_values = font_values
        self.font_family_var = tk.StringVar(value=self.DEFAULT_FONT_FAMILY)
        self.font_size_var = tk.IntVar(value=self.DEFAULT_FONT_SIZE)
        self.bold_menu_var = tk.BooleanVar(value=False)
        self.italic_menu_var = tk.BooleanVar(value=False)
        self.underline_menu_var = tk.BooleanVar(value=False)
        self.center_menu_var = tk.BooleanVar(value=False)
        self.format_painter_menu_var = tk.BooleanVar(value=False)
        self.wrap_text_var = tk.BooleanVar(value=True)
        self.column_mode_var = tk.BooleanVar(value=False)
        self.createMenuBar()
        
        # Treeview themes use a fixed default row height that can be shorter
        # than our configured font, especially with Windows display scaling.
        # Size rows from the actual font metrics and leave a little vertical
        # padding so descenders are not clipped at the bottom.
        tree_style = ttk.Style()
        tree_style.configure(
            'Treeview',
            font=self.tkinter_font,
            rowheight=self.tkinter_font.metrics('linespace') + 4,
        )
        self.tree_tabs = ttk.Notebook(self.window)
        self.tree_tabs.pack(fill='both', expand=True)
        self.tree_tabs.bind('<<NotebookTabChanged>>', self.onTreeViewChanged)
        self.tree_tabs.enable_traversal()
        self.bindContextMenu(self.tree_tabs, self.showTreeTabContextMenu)
        self.tree_tab_context_menu = tk.Menu(self.window, tearoff=False)
        self.tree_tab_context_menu.add_command(label='Close Tree Tab', command=self.closeCurrentTreeTab)

        self.node_context_menu = tk.Menu(self.window, tearoff=False)
        self.node_context_menu.add_command(label='Open Tree in New Tab', command=self.openSelectedTreeTab)
        self.node_context_menu.add_command(label='Open in New Window', command=self.openSelectedNoteInNewWindow)
        self.node_context_menu.add_separator()
        self.node_context_menu.add_command(label='Rename', command=self.renameNode)
        self.node_context_menu.add_command(label='Duplicate', command=self.duplicateNode)
        self.node_context_menu.add_command(label='Move', command=self.beginMoveNode)
        self.node_context_menu.add_command(label='Make Root Node', command=self.makeSelectedNodeRoot)
        self.node_context_menu.add_command(label='Move Up', command=self.moveSelectedNodeUp)
        self.node_context_menu.add_command(label='Move Down', command=self.moveSelectedNodeDown)
        self.node_context_menu.add_command(label='Add Child', command=self.createNewNode)
        self.node_context_menu.add_command(label='Add Root Node', command=self.createRootNode)
        self.node_context_menu.add_separator()
        self.node_context_menu.add_command(label='Archive', command=self.archiveSelectedNode)
        self.node_context_menu.add_command(label='Delete', command=self.deleteNode)
        self.window.bind_all('<Escape>', self.cancelNodeInteraction, add='+')

        self.tab_context_menu = tk.Menu(self.window, tearoff=False)
        self.tab_context_menu.add_command(label='Open in New Window', command=self.openCurrentTabInNewWindow)
        self.tab_context_menu.add_command(
            label='Reload from Disk',
            command=self.reloadCurrentDocument,
        )
        self.tab_context_menu.add_separator()
        self.tab_context_menu.add_command(label='Close Tab', command=self.closeCurrentTab)
        self.tab_context_menu.add_command(label='Close Other Tabs', command=self.closeOtherTabs)

        self.text_context_menu = tk.Menu(self.window, tearoff=False)
        self.rebuildTextContextMenu()

        self.all_notes_view = self.createTreeView()
        self.selectTreeView(self.all_notes_view)
        self.queueNotebookAction(0, self.loadAllNotesTree)

        # Tk widgets are not thread-safe, so queued UI work is drained from the
        # Tk event loop instead of a background thread.
        if self.start_worker:
            self._queue_after_id = self.window.after_idle(self.processActionQueueItem)
        self._attachment_after_id = self.window.after(1000, self.pollOpenedAttachments)
        
        if self.start_mainloop:
            self.window.mainloop()

    @property
    def tree(self):
        return self.active_tree_view.tree

    @property
    def editor_tabs(self):
        return self.active_tree_view.note_tabs

    @property
    def notebook(self):
        return self.editor_tabs

    @property
    def formatting_ribbon(self):
        return self.active_tree_view.ribbon

    @property
    def open_documents_by_path(self):
        return self.active_tree_view.documents_by_path

    def createTreeView(self, root_path=''):
        pane = ttk.PanedWindow(self.tree_tabs, orient='horizontal')
        tree_frame = tk.Frame(pane)
        pane.add(tree_frame)
        tree = ScrollableTreeView(tree_frame, width=230, selectmode='browse')
        tree.pack(fill='both', expand=True)
        tree.heading('#0', text='Nodes', anchor='w')
        tree.column('#0', anchor='w')

        self.bindContextMenu(tree, self.showNodeContextMenu)
        tree.bind('<Button-1>', self.onTreeButtonPress)
        tree.bind('<ButtonRelease-1>', self.scheduleNodePreview, add='+')
        tree.bind('<Double-1>', self.openNodeFromTreeDoubleClick)
        tree.bind(f'<{self.alternate_modifier}-Up>', self.moveSelectedNodeUp, add='+')
        tree.bind(f'<{self.alternate_modifier}-Down>', self.moveSelectedNodeDown, add='+')
        for key in ('Up', 'Down', 'Left', 'Right'):
            tree.bind(f'<KeyRelease-{key}>', self.previewSelectedNodeFromKeyboard, add='+')
        tree.bind('<<TreeviewSelect>>', self.treeOpenClose)
        tree.bind('<<TreeviewOpen>>', self.lazyloadNodes)
        tree.bind('<<TreeviewClose>>', self.lazyUnloadNodes)

        editor_frame = tk.Frame(pane)
        pane.add(editor_frame, weight=1)
        # A pane created offscreen has no usable width until its first map.
        def set_initial_sash():
            if pane.winfo_exists():
                pane.sashpos(0, tree.winfo_reqwidth())

        def position_tree(event):
            pane.unbind('<Map>', map_binding)
            self.window.after_idle(set_initial_sash)

        map_binding = pane.bind('<Map>', position_tree)
        note_tabs = ttk.Notebook(editor_frame)
        ribbon = self.createFormattingRibbon(editor_frame, note_tabs=note_tabs)
        note_tabs.pack(fill='both', expand=True)
        note_tabs.bind('<<NotebookTabChanged>>', self.onEditorTabChanged)
        note_tabs.bind('<Button-2>', self.closeTabAtEvent)
        self.bindContextMenu(note_tabs, self.showTabContextMenu)

        view = NodeTreeView(pane, tree, note_tabs, ribbon, root_path)
        self.tree_views[str(pane)] = view
        self.tree_tabs.add(pane, text=self.treeViewTitle(view))
        self.createDocumentTab(view=view)
        return view

    def treeViewTitle(self, view):
        if not view.root_path:
            return 'All Notes'
        return ' \u203a '.join(decode_filename(part) for part in view.root_path.split(os.sep))

    def selectTreeView(self, view):
        if getattr(self, 'active_tree_view', None) is view:
            return
        self.cancelPendingNodePreview()
        self.cancelMoveNode()
        self.cancelInlineRename()
        self.active_tree_view = view
        self.tree_tabs.select(view.pane)
        if view.needs_refresh:
            self.refreshCurrentTree()
        self.treeOpenClose(None)
        document = self.open_documents.get(view.note_tabs.select())
        self.activateDocument(document, select_tab=False)

    def onTreeViewChanged(self, event):
        view = self.tree_views.get(self.tree_tabs.select())
        if event.widget is self.tree_tabs and view is not None and view is not self.active_tree_view:
            self.selectTreeView(view)
            document = self.open_documents.get(view.note_tabs.select())
            if document is not None:
                document.text.focus_set()

    def loadAllNotesTree(self):
        if self.active_tree_view is self.all_notes_view:
            self.populateNodeTree()
        else:
            self.all_notes_view.needs_refresh = True

    def openSelectedTreeTab(self):
        selection = self.tree.selection()
        if not selection:
            return None
        root_path = self.get_node_path(selection[0])
        for view in self.tree_views.values():
            if os.path.normcase(view.root_path) == os.path.normcase(root_path):
                self.selectTreeView(view)
                return view
        view = self.createTreeView(root_path)
        view.needs_refresh = True
        self.selectTreeView(view)
        self.tryReadShowRTF(None)
        self.text.focus_set()
        return view

    def showTreeTabContextMenu(self, event):
        try:
            index = self.tree_tabs.index(f'@{event.x},{event.y}')
        except tk.TclError:
            return None
        view = self.tree_views[self.tree_tabs.tabs()[index]]
        if view is self.all_notes_view:
            return None
        self.selectTreeView(view)
        return self.postContextMenu(self.tree_tab_context_menu, event)

    def removeTreeView(self, view):
        self.tree_tabs.forget(view.pane)
        del self.tree_views[str(view.pane)]
        view.pane.destroy()

    def closeCurrentTreeTab(self):
        view = self.active_tree_view
        if view is self.all_notes_view:
            return None
        self.syncOpenedAttachments()
        documents = [self.open_documents[tab_id] for tab_id in view.note_tabs.tabs()]
        if any(doc.path and doc.text.edit_modified() for doc in documents):
            save = messagebox.askyesnocancel(
                'Save changes?', 'Save changes to notes in this tree tab before closing?',
                parent=self.window,
            )
            if save is None or (save and self.saveModifiedDocuments(documents) is None):
                return None
        for document in documents:
            self.closeDocument(document.tab_id, force=True, create_placeholder=False)
        self.selectTreeView(self.all_notes_view)
        self.removeTreeView(view)
        return 'break'

    def bindTextEditor(self, editor):
        """Attach editing behavior to a document's text widget."""
        self.bindContextMenu(editor, lambda event: self.showTextContextMenu(event, editor))
        editor.bind(f'<{self.alternate_modifier}-z>', self.toggleTextWrapping)
        self.bindShortcut(editor, 'v', self.pasteFromClipboard)
        self.bindShortcut(editor, 'c', self.copyFromClipboard)
        self.bindShortcut(editor, 'x', self.cutTextSelection)
        self.bindShortcut(editor, 'z', self.undoDocument)
        self.bindShortcut(editor, 'y', self.redoDocument)
        if self.is_macos:
            self.bindShortcut(editor, 'z', self.redoDocument, shift=True)
        self.bindShortcut(editor, 'b', lambda _: self.toggleBoldForSelection())
        self.bindShortcut(editor, 'i', lambda _: self.toggleItalicForSelection())
        self.bindShortcut(editor, 'u', lambda _: self.toggleUnderlineForSelection())
        self.bindShortcut(editor, 'k', self.showInsertHyperlinkDialog)
        self.bindShortcut(editor, 'e', lambda _: self.toggleCenterAlignmentForSelection())
        self.bindShortcut(editor, 'c', self.toggleFormatPainter, shift=True)
        editor.bind(f'<{self.primary_modifier}-Return>', self.toggleChecklistItem)
        editor.bind('<KeyPress>', self.insertTypedTextWithCurrentStyle, add='+')
        editor.bind('<BackSpace>', self.removeListMarkerFromKey, add='+')
        editor.bind('<BackSpace>', self.deleteHorizontalRuleFromKey, add='+')
        editor.bind('<Delete>', self.deleteHorizontalRuleFromKey, add='+')
        editor.bind('<KeyRelease>', self.scheduleToolbarStyleUpdate, add='+')
        editor.bind('<KeyRelease>', self.scheduleCenteredTextLayoutRefresh, add='+')
        editor.bind('<KeyRelease>', self.scheduleTableLayoutRefresh, add='+')
        editor.bind('<KeyRelease>', self.applyFormatPainterAfterKeySelection, add='+')
        editor.bind('<ButtonRelease-1>', self.scheduleToolbarStyleUpdate, add='+')
        editor.bind('<<Selection>>', self.scheduleToolbarStyleUpdate, add='+')
        editor.bind('<Configure>', self.scheduleCenteredTextLayoutRefresh, add='+')
        editor.bind('<Configure>', self.scheduleTableLayoutRefresh, add='+')
        editor.bind('<Configure>', self.scheduleHorizontalRuleLayoutRefresh, add='+')
        editor.bind('<Motion>', self.updateImageResizeCursor, add='+')
        editor.bind('<ButtonPress-1>', self.clickChecklistItem, add='+')
        editor.bind('<ButtonPress-1>', self.beginImageResize, add='+')
        editor.bind('<B1-Motion>', self.dragImageResize, add='+')
        editor.bind('<ButtonRelease-1>', self.finishImageResize, add='+')
        editor.bind('<ButtonRelease-1>', self.applyFormatPainterToSelection, add='+')
        editor.bind(
            '<<Modified>>',
            lambda _event, current_editor=editor: self.onDocumentModified(current_editor),
            add='+',
        )

    def createFormattingRibbon(self, parent, document=None, note_tabs=None):
        def apply(command):
            target = self.open_documents.get(note_tabs.select()) if note_tabs is not None else document
            if target is None or not target.path:
                return None
            if self.active_document is not target:
                self.activateDocument(target)
            self.cancelScheduledToolbarStyleUpdate()
            command()
            self.setToolbarStyleVars(self.currentFormattingStyle())
            target.text.focus_set()

        def apply_font(family):
            apply(lambda: self.applyStylePropertyToSelection('font_family', family))

        def apply_size(size):
            if size == FormattingRibbon.CUSTOM_SIZE:
                apply(self.askForFontSize)
            else:
                apply(lambda: self.applyStylePropertyToSelection('font_size', int(size)))

        ribbon = FormattingRibbon(
            parent, self.font_values, self.FONT_SIZES, apply_font, apply_size,
            bold=lambda: apply(self.toggleBoldForSelection),
            italic=lambda: apply(self.toggleItalicForSelection),
            underline=lambda: apply(self.toggleUnderlineForSelection),
            center=lambda: apply(self.toggleCenterAlignmentForSelection),
            choose_color=lambda: apply(self.chooseTextColorForSelection),
            choose_highlight=lambda: apply(self.chooseHighlightColorForSelection),
            clear_highlight=lambda: apply(self.clearHighlightForSelection),
            bullets=lambda: apply(self.toggleBulletedList),
            checklist=lambda: apply(self.toggleChecklist),
        )
        ribbon.pack(side='top', fill='x')
        ttk.Separator(parent).pack(side='top', fill='x')
        return ribbon

    def bindShortcut(self, widget, key, callback, shift=False, add=None):
        """Bind a primary-key shortcut using Command on macOS and Ctrl elsewhere."""
        shift_part = 'Shift-' if shift else ''
        sequence = f'<{self.primary_modifier}-{shift_part}{key.lower()}>'
        widget.bind(sequence, callback, add=add)
        if shift:
            widget.bind(
                f'<{self.primary_modifier}-Shift-{key.upper()}>',
                callback,
                add=add,
            )
        return sequence

    def bindContextMenu(self, widget, callback):
        """Bind conventional right-click gestures, including macOS Control-click."""
        widget.bind('<Button-3>', callback)
        if self.is_macos:
            # Aqua Tk has historically reported a secondary click as button 2;
            # newer builds can report button 3, so support both spellings.
            widget.bind('<Button-2>', callback)
            widget.bind('<Control-Button-1>', callback)

    def postContextMenu(self, menu, event):
        self.cancelPendingNodePreview()
        # Tk releases its menu grab when the popup is dismissed.
        menu.tk_popup(event.x_root, event.y_root)
        return 'break'

    def createDocumentEditor(self, parent, path, relative_path, window=None):
        editor = ScrollableText(
            parent,
            font=self.tkinter_font,
            cursor=self.TEXT_CURSOR,
            undo=True,
            autoseparators=True,
            maxundo=-1,
        )
        # A pathless tab is only a placeholder for the empty editor area.  It
        # must not accept text that will be discarded when the first note is
        # opened.
        editor.configure(state='normal' if path else 'disabled')
        self.bindTextEditor(editor)
        editor.columns = ColumnEditor(editor.widget)
        editor.boxes = AsciiBoxes(editor.widget, lambda: editor.edit_modified(True))
        def refresh_view():
            editor.boxes.schedule()
            editor.columns.schedule()

        editor.on_view_change = refresh_view
        tab_id = str(editor)
        document = OpenDocument(
            tab_id=tab_id,
            text=editor,
            path=path,
            relative_path=relative_path,
            window=window,
        )
        document.wrap_text = self.wrap_preferences.get(self.normalizeNoteOrderPath(relative_path), True)
        editor.before_delete = (
            lambda start, finish, current_editor=editor:
            self.beforeDocumentTextDelete(current_editor, start, finish)
        )
        editor.after_delete = self.afterDocumentTextDelete
        self.open_documents[tab_id] = document
        editor.edit_modified(False)
        return document

    def createDocumentTab(self, path='', relative_path='', view=None):
        view = view or self.active_tree_view
        document = self.createDocumentEditor(view.note_tabs, path, relative_path)
        document.tree_view = view
        if path:
            self.registerOpenDocumentPath(document)
        view.note_tabs.add(document.text, text=self.documentTabTitle(document))
        return document

    def normalizedDocumentPath(self, path):
        if not path:
            return ''
        return os.path.normcase(os.path.abspath(os.path.normpath(path)))

    def registerOpenDocumentPath(self, document):
        if document.path and document.tree_view is not None:
            document.tree_view.documents_by_path[
                self.normalizedDocumentPath(document.path)
            ] = document
        return document

    def unregisterOpenDocumentPath(self, document, path=None):
        normalized_path = self.normalizedDocumentPath(path or document.path)
        if not normalized_path or document.tree_view is None:
            return None
        documents_by_path = document.tree_view.documents_by_path
        if documents_by_path.get(normalized_path) is not document:
            return None

        replacement = next(
            (
                candidate
                for candidate in reversed(list(self.open_documents.values()))
                if candidate is not document
                and candidate.tree_view is document.tree_view
                and self.normalizedDocumentPath(candidate.path) == normalized_path
            ),
            None,
        )
        if replacement is None:
            documents_by_path.pop(normalized_path, None)
        else:
            documents_by_path[normalized_path] = replacement
        return replacement

    def documentTabTitle(self, document):
        if document.relative_path:
            title = ' \u203a '.join(decode_filename(part) for part in document.relative_path.split(os.sep))
        elif document.path:
            title = os.path.splitext(os.path.basename(document.path))[0]
        else:
            title = 'No note open'
        return f'* {title}' if document.dirty else title

    def updateDocumentTabTitle(self, document):
        try:
            title = self.documentTabTitle(document)
            if document.window is None:
                document.tree_view.note_tabs.tab(document.tab_id, text=title)
            else:
                document.window.title(f'{title} \u2014 SuperText')
        except tk.TclError:
            pass

    def captureActiveDocumentState(self):
        document = self.active_document
        if document is None:
            return None
        document.tkinter_imagelist = self.tkinter_imagelist
        document.embedded_images = self.embedded_images
        document.embedded_files = self.embedded_files
        document.horizontal_rules = self.horizontal_rules
        document.font_table = self.font_table
        document.color_table = self.color_table
        document.style_tags = self.style_tags
        document.style_tag_names = self.style_tag_names
        document.style_tag_counter = self.style_tag_counter
        document.hyperlink_tags = self.hyperlink_tags
        document.hyperlink_tag_counter = self.hyperlink_tag_counter
        document.typing_style = self.typing_style.copy()
        document.current_text_cursor = self.current_text_cursor
        document.image_resize_state = self.image_resize_state
        if document.path:
            document.dirty = bool(document.text.edit_modified())
        self.updateDocumentTabTitle(document)
        return document

    def activateDocument(self, document, select_tab=True, synchronize_current=True):
        if document is None:
            return None
        self.cancelPendingNodePreview()
        if self.active_document is not document:
            self.cancelFormatPainter()
            if synchronize_current:
                self.synchronizeOpenDocumentCopies(self.active_document)
            self.cancelScheduledToolbarStyleUpdate()
            self.cancelScheduledCenteredTextLayoutRefresh()
            self.cancelScheduledTableLayoutRefresh()
            self.cancelScheduledHorizontalRuleLayoutRefresh()
            self.captureActiveDocumentState()

        self.active_document = document
        self.text = document.text
        self.openFile = document.path
        document.text.configure(state='normal' if document.path else 'disabled')
        self.tkinter_imagelist = document.tkinter_imagelist
        self.embedded_images = document.embedded_images
        self.embedded_files = document.embedded_files
        self.horizontal_rules = document.horizontal_rules
        self.font_table = document.font_table
        self.color_table = document.color_table
        self.style_tags = document.style_tags
        self.style_tag_names = document.style_tag_names
        self.style_tag_counter = document.style_tag_counter
        self.hyperlink_tags = document.hyperlink_tags
        self.hyperlink_tag_counter = document.hyperlink_tag_counter
        self.typing_style = document.typing_style.copy()
        self.current_text_cursor = document.current_text_cursor
        self.image_resize_state = document.image_resize_state
        # Cursor state is cached per document, but Tk keeps the configured
        # cursor on the widget itself. Reapply it when activating a document
        # so replacing a note in an existing tab cannot leave a stale resize
        # cursor on the text widget while the cache already says "xterm".
        self.configureTextCursor(self.current_text_cursor, force=True)

        if select_tab and document.tree_view is not None:
            document.tree_view.note_tabs.select(document.tab_id)
        document.text.set_wrap(document.wrap_text)
        self.wrap_text_var.set(document.wrap_text)
        self.column_mode_var.set(document.text.columns.mode)
        document.text.boxes.schedule()
        if self.document_find is not None and self.document_find.exists():
            self.document_find.schedule()
        ribbon = self.activeFormattingRibbon()
        if ribbon is not None:
            ribbon.set_enabled(bool(document.path))
        self.setToolbarStyleVars(self.currentFormattingStyle())
        self.scheduleCenteredTextLayoutRefresh()
        self.scheduleTableLayoutRefresh()
        self.scheduleHorizontalRuleLayoutRefresh()
        return document

    def documentContentHash(self, data):
        return hashlib.sha256(data.encode('utf-8')).hexdigest()

    def resetDocumentState(self, document):
        document.tkinter_imagelist = []
        document.embedded_images = {}
        document.embedded_files = {}
        document.horizontal_rules = {}
        document.font_table = {0: self.DEFAULT_FONT_FAMILY}
        document.color_table = {0: self.DEFAULT_TEXT_COLOR}
        document.style_tags = {}
        document.style_tag_names = {}
        document.style_tag_counter = 0
        document.hyperlink_tags = {}
        document.hyperlink_tag_counter = 0
        document.typing_style = self.defaultTextStyle()
        document.formatting_undo_stack.clear()
        document.formatting_redo_stack.clear()
        document.current_text_cursor = self.TEXT_CURSOR
        document.image_resize_state = None

    def replaceDocumentContent(self, document, parsed_rtf, content_hash, dirty):
        """Replace one editor from a shared node snapshot without selecting it."""
        original_document = self.active_document
        document.loading = True
        self.resetDocumentState(document)
        self.activateDocument(
            document,
            select_tab=False,
            synchronize_current=False,
        )

        try:
            self.clearDocumentResources(document)
            self.text.delete('1.0', 'end')
            self.text.edit_reset()
            self.displayNestedRTFStructure(parsed_rtf)
            self.text.edit_reset()
            self.text.edit_modified(bool(dirty))
            document.dirty = bool(dirty)
            document.content_hash = content_hash
            self.updateToolbarStyleFromSelection()
            self.captureActiveDocumentState()
            self.updateDocumentTabTitle(document)
        finally:
            document.loading = False
            if original_document is not None and original_document is not document:
                self.activateDocument(
                    original_document,
                    select_tab=False,
                    synchronize_current=False,
                )

    def synchronizeOpenDocumentCopies(self, document, data=None, dirty=None):
        """Copy the latest content to every other editor showing the same node."""
        if document is None or not document.path or document is not self.active_document:
            return None

        normalized_path = self.normalizedDocumentPath(document.path)
        copies = [
            candidate
            for candidate in self.open_documents.values()
            if candidate is not document
            and self.normalizedDocumentPath(candidate.path) == normalized_path
        ]
        if not copies:
            return None

        if data is None:
            data = self.convertToRTF('1.0', 'end')
        if dirty is None:
            dirty = document.dirty or bool(document.text.edit_modified())
        content_hash = self.documentContentHash(data)
        document.content_hash = content_hash
        document.dirty = bool(dirty)

        parsed_rtf = None
        for copy in copies:
            if copy.content_hash == content_hash:
                copy.text.edit_modified(bool(dirty))
                copy.dirty = bool(dirty)
                self.updateDocumentTabTitle(copy)
                continue
            if parsed_rtf is None:
                parsed_rtf = RTFParser(data).parseme()
            self.replaceDocumentContent(
                copy,
                parsed_rtf,
                content_hash,
                dirty,
            )
        return None

    def activateMainEditor(self, event=None):
        if self.active_document is None or self.active_document.tree_view is not self.active_tree_view:
            self.activateDocument(self.open_documents.get(self.editor_tabs.select()), select_tab=False)

    def onEditorTabChanged(self, event=None):
        if event is not None and event.widget is not self.editor_tabs:
            return None
        if self.active_document is not None and self.active_document.window is not None:
            focus = self.window.focus_displayof()
            if focus is not None and focus.winfo_toplevel() is self.active_document.window:
                return None
        tab_id = self.editor_tabs.select()
        document = self.open_documents.get(tab_id)
        if document is None:
            return None
        self.activateDocument(document, select_tab=False)
        if document.relative_path:
            self.selectNodePath(document.relative_path, open_document=False)
        document.text.focus_set()
        return None

    def onDocumentModified(self, editor):
        document = self.open_documents.get(str(editor))
        if document is None:
            return None
        modified = bool(editor.edit_modified())
        if document.loading:
            if modified:
                editor.edit_modified(False)
            return None
        document.dirty = modified and bool(document.path)
        self.updateDocumentTabTitle(document)
        editor.boxes.schedule()
        if self.document_find is not None and self.document_find.exists():
            self.document_find.schedule()
        return None

    def markCurrentDocumentModified(self):
        document = self.active_document
        if document is None or document.loading or not document.path:
            return None
        self.text.edit_modified(True)
        document.dirty = True
        self.updateDocumentTabTitle(document)
        return None

    def selectDocumentTab(self, document):
        self.selectTreeView(document.tree_view)
        self.activateDocument(document)
        document.text.focus_set()
        return document

    def tabIdAtEvent(self, event):
        try:
            return self.editor_tabs.tabs()[self.editor_tabs.index(f'@{event.x},{event.y}')]
        except (tk.TclError, IndexError):
            return None

    def closeTabAtEvent(self, event):
        tab_id = self.tabIdAtEvent(event)
        if tab_id is not None:
            self.closeDocumentTab(tab_id)
        return 'break'

    def showTabContextMenu(self, event):
        tab_id = self.tabIdAtEvent(event)
        if tab_id is None:
            return None
        self.editor_tabs.select(tab_id)
        document = self.open_documents[tab_id]
        self.activateDocument(document, select_tab=False)
        self.tab_context_menu.entryconfigure(
            'Open in New Window', state='normal' if document.path else 'disabled',
        )
        return self.postContextMenu(self.tab_context_menu, event)

    def closeCurrentTab(self, event=None):
        tab_id = self.editor_tabs.select()
        if tab_id:
            self.closeDocumentTab(tab_id)
        return 'break'

    def closeOtherTabs(self):
        selected_tab = self.editor_tabs.select()
        for tab_id in list(self.editor_tabs.tabs()):
            if tab_id != selected_tab and not self.closeDocumentTab(tab_id):
                break
        return 'break'

    def closeDocumentTab(self, tab_id, force=False, create_placeholder=True):
        return self.closeDocument(tab_id, force, create_placeholder)

    def closeDocument(self, document_id, force=False, create_placeholder=True):
        self.syncOpenedAttachments()
        document = self.open_documents.get(document_id)
        if document is None:
            return True

        if document is self.active_document:
            self.captureActiveDocumentState()
        if document.path and document.text.edit_modified() and not force:
            answer = messagebox.askyesnocancel(
                'Save changes?',
                f'Save changes to {self.documentTabTitle(document).lstrip("* ")} before closing?',
                parent=document.window or self.window,
            )
            if answer is None:
                return False
            if answer:
                self.activateDocument(document, select_tab=False)
                if not self.writeCurrentDocument(show_confirmation=False):
                    return False

        if document.window is None:
            self.unregisterOpenDocumentPath(document)
        self.open_documents.pop(document_id, None)
        if document is self.active_document:
            self.cancelScheduledToolbarStyleUpdate()
            self.cancelScheduledCenteredTextLayoutRefresh()
            self.cancelScheduledTableLayoutRefresh()
            self.cancelScheduledHorizontalRuleLayoutRefresh()
            self.active_document = None
        try:
            document.text.columns.destroy()
            if document.window is None:
                document.tree_view.note_tabs.forget(document_id)
                document.text.destroy()
            else:
                document.window.destroy()
        except tk.TclError:
            pass

        view = document.tree_view
        if create_placeholder and view is not None and not view.note_tabs.tabs():
            self.createDocumentTab(view=view)
        if self.active_document is None:
            self.activateMainEditor()
        return True

    def closeWindow(self):
        for document_id in list(self.open_documents):
            if not self.closeDocument(document_id, create_placeholder=False):
                for view in self.tree_views.values():
                    if not view.note_tabs.tabs():
                        self.createDocumentTab(view=view)
                self.activateMainEditor()
                return None
        self.window.destroy()
        return 'break'

    def showNodeContextMenu(self, event):
        """Select the node under the pointer and show its context menu."""
        if self.move_source_node is not None:
            self.cancelMoveNode()
            return 'break'

        node = self.tree.identify('item', event.x, event.y)
        if not node:
            return None

        self.tree.selection_set(node)
        self.tree.focus(item=node)
        self.selected_node = node

        return self.postContextMenu(self.node_context_menu, event)

    def openSelectedNoteInNewWindow(self):
        selection = self.tree.selection()
        if selection:
            return self.openNoteInNewWindow(self.get_node_path(selection[0]))
        return None

    def openCurrentTabInNewWindow(self):
        document = self.open_documents.get(self.editor_tabs.select())
        if document is not None and document.path:
            return self.openNoteInNewWindow(document.relative_path)
        return None

    def findNoteWindow(self, normalized_path):
        return next((
            document for document in self.open_documents.values()
            if document.window is not None and self.normalizedDocumentPath(document.path) == normalized_path
        ), None)

    def snapshotOpenDocument(self, document):
        self.syncOpenedAttachments()
        original_document = self.active_document
        if original_document is not document:
            self.activateDocument(document, select_tab=False, synchronize_current=False)
        try:
            data = self.convertToRTF('1.0', 'end')
            document.content_hash = self.documentContentHash(data)
            return data, bool(document.text.edit_modified())
        except (OSError, ValueError) as exc:
            messagebox.showerror('Error Reading Node', f'Could not open note: {exc}', parent=self.window)
            return None
        finally:
            if original_document is not document:
                self.activateDocument(original_document, select_tab=False, synchronize_current=False)

    def openNoteInNewWindow(self, relative_path):
        """Open a single note, using an already open copy when available."""
        relative_path = os.path.normpath(relative_path)
        if relative_path == '.':
            return None
        self.cancelPendingNodePreview()
        try:
            if os.path.isabs(relative_path):
                raise ValueError('Expected a note path relative to the notebook')
            path = self.resolveNodePath(relative_path) + '.rtf'
        except ValueError as exc:
            messagebox.showerror('Error Reading Node', str(exc), parent=self.window)
            return None
        normalized_path = self.normalizedDocumentPath(path)
        document = self.findNoteWindow(normalized_path)
        if document is not None:
            if self.active_document is not document:
                self.activateDocument(document)
            document.window.deiconify()
            document.window.lift()
            document.text.widget.focus_force()
            return document

        source = self.active_document
        if source is None or self.normalizedDocumentPath(source.path) != normalized_path:
            source = self.open_documents_by_path.get(normalized_path) or self.findOpenDocument(normalized_path)

        dirty = False
        if source is not None:
            snapshot = self.snapshotOpenDocument(source)
            if snapshot is None:
                return None
            data, dirty = snapshot
        else:
            data = self.readNoteFile(path)
            if data is None:
                return None

        parsed_rtf = self.parseNoteForOpening(data)
        if parsed_rtf is None:
            return None

        window = tk.Toplevel(self.window)
        window.withdraw()
        width = min(760, window.winfo_screenwidth() - 40)
        height = min(520, window.winfo_screenheight() - 140)
        window.geometry(f'{width}x{height}')
        document = self.createDocumentEditor(window, path, relative_path, window=window)
        document.text.configure(padx=8, pady=6)
        document.ribbon = self.createFormattingRibbon(window, document)
        actions = ttk.Frame(window, padding=(8, 6))
        actions.pack(side='bottom', fill='x')
        document.text.pack(fill='both', expand=True)

        def save(event=None):
            if self.active_document is not document:
                self.activateDocument(document)
            return self.saveRTFShortcut(event)

        def close(event=None):
            self.closeDocument(document.tab_id)
            return 'break'

        ttk.Button(actions, text='Save', command=save).pack(side='right')
        self.bindShortcut(window, 's', save)
        self.bindShortcut(window, 'w', close)
        window.protocol('WM_DELETE_WINDOW', close)

        def activate(event):
            if self.active_document is not document:
                self.activateDocument(document)

        window.bind('<FocusIn>', activate)

        try:
            self.replaceDocumentContent(document, parsed_rtf, self.documentContentHash(data), dirty)
        except (OSError, ValueError, tk.TclError) as exc:
            self.closeDocument(document.tab_id, force=True)
            messagebox.showerror('Error Reading Node', f'Could not display note: {exc}', parent=self.window)
            return None
        self.activateDocument(document)
        document.text.mark_set('insert', '1.0')
        self.updateToolbarStyleFromSelection()
        document.text.see('1.0')
        window.deiconify()
        window.lift()
        document.text.widget.focus_force()
        return document

    def cancelPendingNodePreview(self):
        self.node_preview_press = None
        if self.tree_single_click_after_id is not None:
            try:
                self.window.after_cancel(self.tree_single_click_after_id)
            except tk.TclError:
                pass
            self.tree_single_click_after_id = None
        return None

    def treeNoteAtPointer(self, event):
        if event.widget is not self.tree.widget:
            return ''
        if self.tree.widget.identify_element(event.x, event.y) == 'Treeitem.indicator':
            return ''
        return self.tree.identify('item', event.x, event.y)

    def onTreeButtonPress(self, event):
        self.cancelPendingNodePreview()
        if self.move_source_node is not None:
            return self.completeMoveNode(event)
        node = self.treeNoteAtPointer(event)
        if node:
            self.node_preview_press = (event.widget, node)
        return None

    def scheduleNodePreview(self, event):
        press = self.node_preview_press
        self.node_preview_press = None
        # A menu or dialog can uncover the tree while a button is held.
        # Preview only after a press and release on the same tree row.
        if press is None or press != (event.widget, self.treeNoteAtPointer(event)):
            return None

        _tree, node = press
        self.cancelPendingNodePreview()
        self.tree_single_click_after_id = self.window.after(
            self.TREE_SINGLE_CLICK_DELAY_MS,
            lambda: self.previewNodeInFirstTab(node),
        )
        return None

    def previewNodeInFirstTab(self, node):
        self.tree_single_click_after_id = None
        try:
            self.tree.item(node)
        except tk.TclError:
            return None

        tabs = self.editor_tabs.tabs()
        if not tabs:
            return None
        first_document = self.open_documents.get(tabs[0])
        if first_document is None:
            return None
        self.activateDocument(first_document)

        self.tree.selection_set(node)
        self.tree.focus(item=node)
        self.selected_node = node
        return self.tryReadShowRTF(
            None,
            open_in_new_tab=False,
            reuse_open_tab=False,
        )

    def previewSelectedNodeFromKeyboard(self, event=None):
        """Preview the node selected by Tk's completed arrow-key navigation."""
        selection = self.tree.selection()
        if not selection:
            return None
        return self.previewNodeInFirstTab(selection[0])

    def openNodeFromTreeDoubleClick(self, event):
        self.cancelPendingNodePreview()
        node = self.treeNoteAtPointer(event)
        if not node:
            return None

        self.tree.selection_set(node)
        self.tree.focus(item=node)
        self.selected_node = node
        self.tryReadShowRTF(
            event,
            open_in_new_tab=True,
            force_new_tab=True,
        )
        return 'break'

    def showTextContextMenu(self, event, editor=None):
        """Show editing actions for the document at the pointer position."""
        document = self.open_documents.get(str(editor))
        if document is not None and document is not self.active_document:
            self.activateDocument(document)
        pointer_index = self.text.index(f'@{event.x},{event.y}')
        self.context_table_range = (
            self.repairableTableRangeAtIndex(pointer_index)
            or self.tableRangeAtIndex(pointer_index)
        )
        self.context_table_line = int(pointer_index.split('.')[0])
        self.context_table_column = self.tableColumnAtIndex(pointer_index)
        image_hit = self.embeddedImageAtPoint(event.x, event.y)
        self.context_image_name = image_hit["name"] if image_hit else None
        self.context_hyperlink_tag = self.hyperlinkTagAt(pointer_index)
        self.context_hyperlink_index = pointer_index
        selection = self.text.tag_ranges('sel')
        pointer_is_selected = (
            selection
            and self.text.compare(pointer_index, '>=', 'sel.first')
            and self.text.compare(pointer_index, '<', 'sel.last')
        )

        if not pointer_is_selected:
            self.text.tag_remove('sel', '1.0', 'end')
            self.text.mark_set('insert', pointer_index)

        has_selection = bool(self.text.tag_ranges('sel'))
        self.rebuildTextContextMenu(
            has_selection=has_selection,
            has_image=bool(self.context_image_name),
            has_table=bool(self.context_table_range),
            has_hyperlink=bool(self.context_hyperlink_tag),
        )
        self.text.focus_set()

        return self.postContextMenu(self.text_context_menu, event)

    def rebuildTextContextMenu(
        self,
        has_selection=False,
        has_image=False,
        has_table=False,
        has_hyperlink=False,
    ):
        """Populate the document context menu with applicable actions only."""
        editing_commands = []
        if has_selection:
            editing_commands.extend((
                ('Cut', self.cutTextSelection),
                ('Copy', self.copyFromClipboard),
            ))
        if has_image:
            editing_commands.append(
                ('Copy Image', self.copyContextImageToClipboard),
            )
        editing_commands.append(('Paste', self.pasteFromClipboard))

        table_copy_commands = []
        table_edit_commands = []
        if has_table:
            table_copy_commands.extend((
                ('Copy Table as TSV', self.copyTableAsTSV),
                ('Copy Table as HTML', self.copyTableAsHTML),
            ))
            table_edit_commands.extend((
                ('Add Row Below', self.addTableRowBelow),
                ('Add Column Right', self.addTableColumnRight),
                ('Reformat Table', self.reformatTable),
            ))

        hyperlink_commands = []
        if has_hyperlink:
            hyperlink_commands.extend((
                ('Copy Link', self.copyContextHyperlink),
                ('Edit Link...', self.editContextHyperlink),
            ))
        if has_selection:
            hyperlink_commands.append(
                ('Insert Hyperlink...', self.showInsertHyperlinkDialog),
            )

        command_groups = (
            (
                ('Undo', self.undoDocument),
                ('Redo', self.redoDocument),
            ),
            editing_commands,
            table_copy_commands,
            table_edit_commands,
            hyperlink_commands,
        )

        self.text_context_menu.delete(0, 'end')
        added_group = False
        for commands in command_groups:
            if not commands:
                continue
            if added_group:
                self.text_context_menu.add_separator()
            for label, command in commands:
                self.text_context_menu.add_command(
                    label=label,
                    command=command,
                )
            added_group = True
        return None

    def createMenuBar(self):
        # Aqua Tk recognizes specially named children of a named menubar.  In
        # particular, the Apple menu must already exist the first time the
        # menubar is attached or Tk installs a hidden default in its place.
        menu_bar = tk.Menu(
            self.window,
            name='menubar',
            tearoff=False,
        )
        self.menu_bar = menu_bar
        self.menus = {}
        primary = self.primary_accelerator
        alternate = self.alternate_accelerator

        def create_menu(**options):
            return tk.Menu(menu_bar, tearoff=False, postcommand=self.cancelPendingNodePreview, **options)

        if self.is_macos:
            application_menu = create_menu(name='apple')
            self.menus['application'] = application_menu
            menu_bar.add_cascade(label='SuperText', menu=application_menu)

        file_menu = create_menu()
        self.menus['file'] = file_menu
        file_menu.add_command(label='Open Notebook...', command=self.chooseNotebook)
        file_menu.add_command(label='Open Default Notebook', command=self.openDefaultNotebook)
        file_menu.add_command(label='Set Default Notebook...', command=self.chooseDefaultNotebook)
        file_menu.add_separator()
        file_menu.add_command(label='Save', accelerator=f'{primary}+S', command=self.saveRTF)
        file_menu.add_command(label='Save All', accelerator=f'{primary}+Shift+S', command=self.saveAllTabs)
        file_menu.add_command(
            label='Reload from Disk',
            accelerator=f'{primary}+R',
            command=self.reloadCurrentDocument,
        )
        file_menu.add_command(label='Close Tab', accelerator=f'{primary}+W', command=self.closeCurrentTab)
        file_menu.add_separator()
        file_menu.add_command(
            label='Quit SuperText' if self.is_macos else 'Exit',
            accelerator=f'{primary}+Q' if self.is_macos else '',
            command=self.closeWindow,
        )
        menu_bar.add_cascade(label='File', menu=file_menu)

        edit_menu = create_menu()
        self.menus['edit'] = edit_menu
        edit_menu.add_command(label='Undo', accelerator=f'{primary}+Z', command=self.undoDocument)
        redo_accelerator = f'{primary}+Shift+Z' if self.is_macos else f'{primary}+Y'
        edit_menu.add_command(label='Redo', accelerator=redo_accelerator, command=self.redoDocument)
        edit_menu.add_separator()
        edit_menu.add_command(label='Find in Document...', accelerator=f'{primary}+F', command=self.showDocumentFind)
        edit_menu.add_command(label='Find Next', accelerator='F3', command=lambda: self.findDocumentMatch(1))
        edit_menu.add_command(label='Find Previous', accelerator='Shift+F3', command=lambda: self.findDocumentMatch(-1))
        edit_menu.add_command(
            label='Search All Notes...',
            accelerator=f'{primary}+Shift+F',
            command=self.showSearchDialog,
        )
        menu_bar.add_cascade(label='Edit', menu=edit_menu)

        view_menu = create_menu()
        self.menus['view'] = view_menu
        view_menu.add_checkbutton(
            label='Wrap Text',
            accelerator=f'{alternate}+Z',
            variable=self.wrap_text_var,
            command=self.applyTextWrappingFromMenu,
        )
        view_menu.add_checkbutton(label='Column Editing', variable=self.column_mode_var,
                                 command=self.toggleColumnEditing)
        menu_bar.add_cascade(label='View', menu=view_menu)

        node_menu = create_menu()
        self.menus['nodes'] = node_menu
        node_menu.add_command(label='Open Tree in New Tab', command=self.openSelectedTreeTab)
        node_menu.add_command(label='Close Tree Tab', command=self.closeCurrentTreeTab)
        node_menu.add_command(label='Open in New Window', command=self.openSelectedNoteInNewWindow)
        node_menu.add_command(label='Update', command=self.refreshNodeTrees)
        node_menu.add_separator()
        node_menu.add_command(label='Add Root Node', command=self.createRootNode)
        node_menu.add_command(label='Add Child', command=self.createNewNode)
        node_menu.add_command(label='Rename', command=self.renameNode)
        node_menu.add_command(label='Move', command=self.beginMoveNode)
        node_menu.add_command(label='Make Root Node', command=self.makeSelectedNodeRoot)
        node_menu.add_command(
            label='Move Up',
            accelerator=f'{alternate}+Up',
            command=self.moveSelectedNodeUp,
        )
        node_menu.add_command(
            label='Move Down',
            accelerator=f'{alternate}+Down',
            command=self.moveSelectedNodeDown,
        )
        node_menu.add_command(label='Archive', command=self.archiveSelectedNode)
        node_menu.add_command(label='Browse Archive...', command=self.showArchiveDialog)
        node_menu.add_separator()
        node_menu.add_command(label='Delete', command=self.deleteNode)
        menu_bar.add_cascade(label='Nodes', menu=node_menu)

        insert_menu = create_menu()
        self.menus['insert'] = insert_menu
        insert_menu.add_command(
            label='Hyperlink...',
            accelerator=f'{primary}+K',
            command=self.showInsertHyperlinkDialog,
        )
        insert_menu.add_command(
            label='Special Character...',
            command=self.showInsertSpecialCharacterDialog,
        )
        insert_menu.add_command(label='Table...', command=self.showInsertTableDialog)
        insert_menu.add_command(label='ASCII Text Box...', command=self.showAsciiBoxDialog)
        insert_menu.add_command(
            label='Horizontal Line',
            command=self.insertHorizontalRule,
        )
        insert_menu.add_separator()
        insert_menu.add_command(label='Bulleted List', command=self.toggleBulletedList)
        insert_menu.add_command(label='Checklist', command=self.toggleChecklist)
        insert_menu.add_command(label='Toggle Checkbox', accelerator=f'{primary}+Enter',
                                command=self.toggleChecklistItem)
        menu_bar.add_cascade(label='Insert', menu=insert_menu)

        format_menu = create_menu()
        self.menus['format'] = format_menu

        format_menu.add_command(label='Font Family...', command=self.showFontFamilyDialog)

        size_menu = tk.Menu(format_menu, tearoff=False)
        for size in self.FONT_SIZES:
            size_menu.add_radiobutton(
                label=str(size),
                variable=self.font_size_var,
                value=size,
                command=self.applySelectedFontSize,
            )
        size_menu.add_separator()
        size_menu.add_command(label='Custom...', command=self.askForFontSize)
        format_menu.add_cascade(label='Font Size', menu=size_menu)

        format_menu.add_command(label='Text Color...', command=self.chooseTextColorForSelection)
        format_menu.add_command(label='Highlight Color...', command=self.chooseHighlightColorForSelection)
        format_menu.add_command(label='No Highlight', command=self.clearHighlightForSelection)
        format_menu.add_separator()
        format_menu.add_checkbutton(
            label='Format Painter',
            accelerator=f'{primary}+Shift+C',
            variable=self.format_painter_menu_var,
            command=self.toggleFormatPainter,
        )
        format_menu.add_separator()
        format_menu.add_checkbutton(
            label='Bold',
            accelerator=f'{primary}+B',
            variable=self.bold_menu_var,
            command=self.toggleBoldForSelection,
        )
        format_menu.add_checkbutton(
            label='Italic',
            accelerator=f'{primary}+I',
            variable=self.italic_menu_var,
            command=self.toggleItalicForSelection,
        )
        format_menu.add_checkbutton(
            label='Underline',
            accelerator=f'{primary}+U',
            variable=self.underline_menu_var,
            command=self.toggleUnderlineForSelection,
        )
        format_menu.add_checkbutton(
            label='Centered Text',
            accelerator=f'{primary}+E',
            variable=self.center_menu_var,
            command=self.applyCenterAlignmentFromMenu,
        )
        menu_bar.add_cascade(label='Format', menu=format_menu)

        if self.is_macos:
            window_menu = create_menu(name='window')
            help_menu = create_menu(name='help')
            self.menus['window'] = window_menu
            self.menus['help'] = help_menu
            menu_bar.add_cascade(label='Window', menu=window_menu)
            menu_bar.add_cascade(label='Help', menu=help_menu)
            # Make the native Application-menu Quit item follow SuperText's
            # unsaved-document confirmation flow.
            self.window.tk.createcommand('tk::mac::Quit', self.closeWindow)

        self.restoreMenuBar()
        if self.is_macos:
            self.createInlineMenuBar()
        self.window.bind('<FocusIn>', self.restoreMenuBar, add='+')
        self.window.bind('<Map>', self.restoreMenuBar, add='+')
        self.bindShortcut(self.window, 's', self.saveRTFShortcut)
        self.bindShortcut(self.window, 's', self.saveAllTabs, shift=True)
        self.bindShortcut(self.window, 'r', self.reloadCurrentDocument)
        self.bindShortcut(self.window, 'w', self.closeCurrentTab)
        self.bindShortcut(self.window, 'f', self.showSearchDialog, shift=True)
        self.bindShortcut(self.window, 'f', self.showDocumentFind)
        self.window.bind('<F3>', lambda e: self.findDocumentMatch(1))
        self.window.bind('<Shift-F3>', lambda e: self.findDocumentMatch(-1))
        if self.is_macos:
            self.bindShortcut(self.window, 'q', self.closeWindow)
        self.window.bind_all(
            f'<{self.alternate_modifier}-z>',
            self.toggleTextWrapping,
        )

    def createInlineMenuBar(self):
        """Create a visible menu strip inside the window for Aqua Tk."""
        menu_strip = ttk.Frame(self.window, style='SuperText.MenuBar.TFrame')
        self.inline_menu_bar = menu_strip
        self.inline_menu_buttons = {}

        for key, label in (
            ('file', 'File'),
            ('edit', 'Edit'),
            ('view', 'View'),
            ('nodes', 'Nodes'),
            ('insert', 'Insert'),
            ('format', 'Format'),
            ('window', 'Window'),
            ('help', 'Help'),
        ):
            menu = self.menus.get(key)
            if menu is None:
                continue
            button = ttk.Menubutton(
                menu_strip,
                text=label,
                menu=menu,
                direction='below',
                takefocus=True,
            )
            button.pack(side='left', padx=(2, 0), pady=1)
            self.inline_menu_buttons[key] = button

        menu_strip.pack(side='top', fill='x')
        ttk.Separator(self.window, orient='horizontal').pack(
            side='top',
            fill='x',
        )

    def restoreMenuBar(self, event=None):
        """Ensure this toplevel owns the active native/global menu bar."""
        menu_bar = getattr(self, 'menu_bar', None)
        if menu_bar is None:
            return None
        if str(self.window.cget('menu')) != str(menu_bar):
            self.window.configure(menu=menu_bar)
        return None

    def setDocumentTextWrapping(self, document, enabled):
        """Set wrapping for one document without changing its edit state."""
        if document is None:
            return None
        document.wrap_text = bool(enabled)
        for copy in self.open_documents.values():
            if document.path and self.normalizedDocumentPath(copy.path) == self.normalizedDocumentPath(document.path):
                copy.wrap_text = document.wrap_text
                copy.text.set_wrap(document.wrap_text)
        document.text.set_wrap(document.wrap_text)
        if document.path:
            section = 'document_wrapping'
            if not self.config_dict.has_section(section):
                self.config_dict.add_section(section)
            self.wrap_preferences[self.normalizeNoteOrderPath(document.relative_path)] = document.wrap_text
            self.config_dict.set(
                section, self.notebookPreferenceOption('documents'), json.dumps(self.wrap_preferences),
            )
            self.saveNoteOrdering()
        if document is self.active_document:
            self.wrap_text_var.set(document.wrap_text)
            self.scheduleCenteredTextLayoutRefresh()
            self.scheduleTableLayoutRefresh()
        return document.wrap_text

    def applyTextWrappingFromMenu(self):
        """Apply the View menu state to only the active document."""
        return self.setDocumentTextWrapping(
            self.active_document,
            self.wrap_text_var.get(),
        )

    def toggleTextWrapping(self, event=None):
        """Toggle wrapping for the active document (used by Alt+Z)."""
        if self.active_document is None:
            return 'break' if event is not None else None
        self.setDocumentTextWrapping(
            self.active_document,
            not self.active_document.wrap_text,
        )
        return 'break' if event is not None else self.active_document.wrap_text

    def toggleColumnEditing(self):
        self.text.columns.mode = self.column_mode_var.get()
        self.text.columns.clear()

    def documentSearchTargets(self):
        if self.active_document is None or not self.active_document.path:
            return []
        return [self.text.widget] + [box['editor'] for box in self.text.boxes.boxes.values()]

    def showDocumentFind(self, event=None):
        if self.document_find is None or not self.document_find.exists():
            self.document_find = DocumentFind(self.window, self.documentSearchTargets)
        self.document_find.popup.deiconify()
        self.document_find.popup.lift()
        self.document_find.entry.focus_set()
        self.document_find.entry.selection_range(0, 'end')
        return 'break'

    def findDocumentMatch(self, direction):
        if self.document_find is None or not self.document_find.exists():
            return self.showDocumentFind()
        return self.document_find.step(direction)

    def showAsciiBoxDialog(self):
        document = self.active_document
        if document is None or not document.path:
            return None
        path = document.path
        dialog = tk.Toplevel(self.window)
        dialog.title('Insert ASCII Text Box')
        dialog.transient(self.window)
        body = ttk.Frame(dialog, padding=12)
        body.pack(fill='both', expand=True)
        ttk.Label(body, text='Text (editable directly on the page):').grid(row=0, column=0, columnspan=2, sticky='w')
        editor = tk.Text(body, width=40, height=6, wrap='word')
        editor.grid(row=1, column=0, columnspan=2, pady=6)
        width = tk.IntVar(value=24)
        height = tk.IntVar(value=5)
        side = tk.StringVar(value='left')
        for row, label, variable, lower, upper in ((2, 'Width (characters)', width, 8, 80),
                                                   (3, 'Height (lines)', height, 2, 30)):
            ttk.Label(body, text=label).grid(row=row, column=0, sticky='w')
            ttk.Spinbox(body, from_=lower, to=upper, textvariable=variable, width=8).grid(row=row, column=1, sticky='w')
        ttk.Label(body, text='Text flows beside the box:').grid(row=4, column=0, sticky='w')
        ttk.Combobox(body, textvariable=side, values=('left', 'right'), state='readonly', width=8).grid(row=4, column=1, sticky='w')
        def insert():
            if document.tab_id not in self.open_documents or document.path != path:
                dialog.destroy()
                return
            try:
                document.text.boxes.create('insert', editor.get('1.0', 'end-1c'), width.get(), height.get(), side.get())
            except (ValueError, tk.TclError):
                messagebox.showerror('Invalid box dimensions', 'Enter numeric width and height.', parent=dialog)
                return
            document.text.edit_modified(True)
            dialog.destroy()
        ttk.Button(body, text='Insert', command=insert).grid(row=5, column=1, pady=(12, 0), sticky='e')
        dialog.bind('<Escape>', lambda e: dialog.destroy())
        editor.focus_set()

    def clearDocumentResources(self, document):
        """Release Tk windows, fonts and tags when reusing an editor tab."""
        document.text.boxes.clear()
        document.text.columns.clear()
        for child in document.text.widget.winfo_children():
            child.destroy()
        for tag in document.text.tag_names():
            if tag.startswith((self.FORMAT_TAG_PREFIX, self.HYPERLINK_TAG_PREFIX,
                               self.TABLE_TAG_PREFIX, self.ALIGNMENT_TAG_PREFIX)):
                document.text.tag_delete(tag)

    def showSearchDialog(self, event=None):
        if self.search_popup is not None:
            try:
                self.search_popup.lift()
                self.search_entry.focus_set()
                return 'break'
            except tk.TclError:
                self.search_popup = None

        popup = self.search_popup = tk.Toplevel(self.window)
        popup.title('Search All Notes')
        popup.geometry('820x460')
        popup.transient(self.window)
        popup.protocol('WM_DELETE_WINDOW', self.closeSearchDialog)
        popup.grid_columnconfigure(0, weight=1)
        popup.grid_rowconfigure(1, weight=1)

        search_frame = ttk.Frame(popup, padding=(10, 10, 10, 6))
        search_frame.grid(row=0, column=0, sticky='ew')
        search_frame.grid_columnconfigure(0, weight=1)

        self.search_query_var = tk.StringVar()
        self.search_entry = ttk.Entry(
            search_frame,
            textvariable=self.search_query_var,
        )
        self.search_entry.grid(row=0, column=0, sticky='ew', padx=(0, 8))
        self.search_button = ttk.Button(
            search_frame,
            text='Search',
            command=self.startNoteSearch,
        )
        self.search_button.grid(row=0, column=1)
        self.search_include_archived = tk.BooleanVar(master=popup, value=False)
        ttk.Checkbutton(
            search_frame, text='Include archived notes', variable=self.search_include_archived,
        ).grid(row=0, column=2, padx=(12, 0))

        results_frame = ttk.Frame(popup, padding=(10, 0, 10, 6))
        results_frame.grid(row=1, column=0, sticky='nsew')
        results_frame.grid_columnconfigure(0, weight=1)
        results_frame.grid_rowconfigure(0, weight=1)

        self.search_results_tree = ttk.Treeview(
            results_frame,
            columns=('node', 'source', 'context'),
            show='headings',
            selectmode='browse',
        )
        self.search_results_tree.heading('node', text='Node')
        self.search_results_tree.heading('source', text='Source')
        self.search_results_tree.heading('context', text='Matching text')
        self.search_results_tree.column('node', width=240, stretch=False)
        self.search_results_tree.column('source', width=90, stretch=False)
        self.search_results_tree.column('context', width=430, stretch=True)
        self.search_results_tree.grid(row=0, column=0, sticky='nsew')
        result_scrollbar = ttk.Scrollbar(
            results_frame,
            orient='vertical',
            command=self.search_results_tree.yview,
        )
        result_scrollbar.grid(row=0, column=1, sticky='ns')
        self.search_results_tree.configure(yscrollcommand=result_scrollbar.set)
        self.search_results_tree.bind(
            '<Double-1>',
            lambda _event: self.openSelectedSearchResult(),
        )
        self.search_results_tree.bind(
            '<Return>',
            lambda _event: self.openSelectedSearchResult(),
        )

        footer = ttk.Frame(popup, padding=(10, 0, 10, 10))
        footer.grid(row=2, column=0, sticky='ew')
        footer.grid_columnconfigure(0, weight=1)
        self.search_status_var = tk.StringVar(
            value='Enter text to search every saved note.'
        )
        ttk.Label(footer, textvariable=self.search_status_var).grid(
            row=0,
            column=0,
            sticky='w',
        )
        ttk.Button(
            footer,
            text='Open',
            command=self.openSelectedSearchResult,
        ).grid(row=0, column=1, padx=(8, 0))
        ttk.Button(
            footer,
            text='Close',
            command=self.closeSearchDialog,
        ).grid(row=0, column=2, padx=(8, 0))

        self.search_entry.bind('<Return>', lambda _event: self.startNoteSearch())
        self.search_entry.focus_set()
        return 'break'

    def closeSearchDialog(self):
        self.search_generation += 1
        popup = self.search_popup
        self.search_popup = None
        self.search_results = {}
        if popup is not None:
            popup.destroy()

    def startNoteSearch(self):
        query = self.search_query_var.get()
        if not query:
            self.search_status_var.set('Enter text to search every saved note.')
            return None

        self.search_generation += 1
        generation = self.search_generation
        self.search_button.configure(state='disabled')
        self.search_status_var.set('Updating the index and searching\u2026')
        for item in self.search_results_tree.get_children():
            self.search_results_tree.delete(item)
        self.search_results = {}

        worker = threading.Thread(
            target=self._runNoteSearch,
            args=(
                query,
                generation,
                self.search_index,
                self.archive_store if self.search_include_archived.get() else None,
            ),
            daemon=True,
        )
        worker.start()
        return 'break'

    def _runNoteSearch(self, query, generation, search_index, archive_store):
        archived_results = []
        try:
            stats, results = search_index.refresh_and_search(query)
            if archive_store is not None:
                archived_results = archive_store.search(query)
            error = None
        except Exception as exc:
            stats, results = None, []
            error = str(exc)

        # Tk calls must stay on the event-loop thread. The app's existing
        # priority queue is polled there, while indexing remains off-thread.
        self.actionQueue.put(
            PrioritizedItem(
                0,
                lambda: self._showNoteSearchResults(
                    query,
                    generation,
                    stats,
                    results,
                    archived_results,
                    error,
                ),
                "showNoteSearchResults",
            )
        )

    def _showNoteSearchResults(self, query, generation, stats, results, archived_results, error):
        if generation != self.search_generation or self.search_popup is None:
            return None

        self.search_button.configure(state='normal')
        if error is not None:
            self.search_status_var.set(f'Search failed: {error}')
            return None

        for result in [*results, *archived_results]:
            archived = isinstance(result, ArchiveSearchResult)
            item = self.search_results_tree.insert(
                '',
                'end',
                values=(
                    result.note_path if archived else result.path,
                    'Archived' if archived else 'Active',
                    result.snippet,
                ),
            )
            self.search_results[item] = result

        count = len(results) + len(archived_results)
        suffix = ' (first 200 per source)' if 200 in (len(results), len(archived_results)) else ''
        indexed = stats['updated']
        index_note = f' Indexed {indexed} changed note(s).' if indexed else ''
        self.search_status_var.set(
            f'{count} match(es) for \u201c{query}\u201d{suffix}.{index_note}'
        )
        if count:
            first = self.search_results_tree.get_children()[0]
            self.search_results_tree.selection_set(first)
            self.search_results_tree.focus(first)
        return None

    def openSelectedSearchResult(self):
        selection = self.search_results_tree.selection()
        if not selection:
            return None
        result = self.search_results.get(selection[0])
        if isinstance(result, ArchiveSearchResult):
            self.openArchivedNote(result, self.search_popup)
        elif result is not None:
            self.selectNodePath(result.path)
        return 'break'

    def showArchiveDialog(self):
        if self.archive_popup is not None:
            try:
                self.archive_popup.lift()
                self.archive_search_entry.focus_set()
                return 'break'
            except tk.TclError:
                self.archive_popup = None

        popup = self.archive_popup = tk.Toplevel(self.window)
        popup.title('Archived Notes')
        popup.geometry('980x500')
        popup.transient(self.window)
        popup.protocol('WM_DELETE_WINDOW', self.closeArchiveDialog)
        popup.grid_columnconfigure(0, weight=1)
        popup.grid_rowconfigure(1, weight=1)

        search_frame = ttk.Frame(popup, padding=(10, 10, 10, 6))
        search_frame.grid(row=0, column=0, sticky='ew')
        search_frame.grid_columnconfigure(0, weight=1)
        self.archive_query_var = tk.StringVar()
        self.archive_search_entry = ttk.Entry(
            search_frame,
            textvariable=self.archive_query_var,
        )
        self.archive_search_entry.grid(row=0, column=0, sticky='ew', padx=(0, 8))
        self.archive_search_button = ttk.Button(
            search_frame,
            text='Search Archive',
            command=self.startArchiveSearch,
        )
        self.archive_search_button.grid(row=0, column=1)

        results_frame = ttk.Frame(popup, padding=(10, 0, 10, 6))
        results_frame.grid(row=1, column=0, sticky='nsew')
        results_frame.grid_columnconfigure(0, weight=1)
        results_frame.grid_rowconfigure(0, weight=1)
        self.archive_results_tree = ttk.Treeview(
            results_frame,
            columns=('note', 'archived_root', 'archived_at', 'context'),
            show='headings',
            selectmode='browse',
        )
        self.archive_results_tree.heading('note', text='Archived note')
        self.archive_results_tree.heading('archived_root', text='Restore bundle')
        self.archive_results_tree.heading('archived_at', text='Archived')
        self.archive_results_tree.heading('context', text='Matching text')
        self.archive_results_tree.column('note', width=220, stretch=False)
        self.archive_results_tree.column('archived_root', width=180, stretch=False)
        self.archive_results_tree.column('archived_at', width=170, stretch=False)
        self.archive_results_tree.column('context', width=360, stretch=True)
        self.archive_results_tree.grid(row=0, column=0, sticky='nsew')
        scrollbar = ttk.Scrollbar(
            results_frame,
            orient='vertical',
            command=self.archive_results_tree.yview,
        )
        scrollbar.grid(row=0, column=1, sticky='ns')
        self.archive_results_tree.configure(yscrollcommand=scrollbar.set)
        self.archive_results_tree.bind(
            '<Double-1>',
            lambda _event: self.openSelectedArchiveResult(),
        )
        self.archive_results_tree.bind(
            '<Return>',
            lambda _event: self.openSelectedArchiveResult(),
        )

        footer = ttk.Frame(popup, padding=(10, 0, 10, 10))
        footer.grid(row=2, column=0, sticky='ew')
        footer.grid_columnconfigure(0, weight=1)
        self.archive_status_var = tk.StringVar(
            value='Loading archived notes\u2026'
        )
        ttk.Label(footer, textvariable=self.archive_status_var).grid(
            row=0,
            column=0,
            sticky='w',
        )
        ttk.Button(
            footer,
            text='Open Note',
            command=self.openSelectedArchiveResult,
        ).grid(row=0, column=1, padx=(8, 0))
        ttk.Button(
            footer,
            text='Restore Bundle',
            command=self.restoreSelectedArchive,
        ).grid(row=0, column=2, padx=(8, 0))
        ttk.Button(
            footer,
            text='Close',
            command=self.closeArchiveDialog,
        ).grid(row=0, column=3, padx=(8, 0))

        self.archive_search_entry.bind(
            '<Return>',
            lambda _event: self.startArchiveSearch(),
        )
        self.archive_search_entry.focus_set()
        self.startArchiveSearch()
        return 'break'

    def closeArchiveDialog(self):
        self.archive_generation += 1
        popup = self.archive_popup
        self.archive_popup = None
        self.archive_results = {}
        if popup is not None:
            popup.destroy()

    def startArchiveSearch(self):
        query = self.archive_query_var.get()
        self.archive_generation += 1
        generation = self.archive_generation
        self.archive_search_button.configure(state='disabled')
        self.archive_status_var.set('Searching compressed archives\u2026')
        for item in self.archive_results_tree.get_children():
            self.archive_results_tree.delete(item)
        self.archive_results = {}

        worker = threading.Thread(
            target=self._runArchiveSearch,
            args=(query, generation, self.archive_store),
            daemon=True,
        )
        worker.start()
        return 'break'

    def _runArchiveSearch(self, query, generation, archive_store):
        try:
            results = archive_store.search(query)
            error = None
        except Exception as exc:
            results = []
            error = str(exc)
        self.actionQueue.put(
            PrioritizedItem(
                0,
                lambda: self._showArchiveSearchResults(
                    query,
                    generation,
                    results,
                    error,
                ),
                "showArchiveSearchResults",
            )
        )

    def _showArchiveSearchResults(self, query, generation, results, error):
        if generation != self.archive_generation or self.archive_popup is None:
            return None
        self.archive_search_button.configure(state='normal')
        if error is not None:
            self.archive_status_var.set(f'Archive search failed: {error}')
            return None

        for result in results:
            archived_at = result.archived_at.replace('T', ' ')[:19] + ' UTC'
            item = self.archive_results_tree.insert(
                '',
                'end',
                values=(
                    result.note_path,
                    result.archived_path,
                    archived_at,
                    result.snippet,
                ),
            )
            self.archive_results[item] = result

        count = len(results)
        suffix = '' if count != 200 else ' (first 200)'
        if query:
            status = f'{count} archived match(es) for \u201c{query}\u201d{suffix}.'
        else:
            status = f'{count} archived note(s){suffix}.'
        self.archive_status_var.set(status)
        if results:
            first = self.archive_results_tree.get_children()[0]
            self.archive_results_tree.selection_set(first)
            self.archive_results_tree.focus(first)
        return None

    def selectedArchiveResult(self):
        selection = self.archive_results_tree.selection()
        return self.archive_results.get(selection[0]) if selection else None

    def openSelectedArchiveResult(self):
        result = self.selectedArchiveResult()
        if result is not None:
            self.openArchivedNote(result, self.archive_popup)
        return 'break'

    def openArchivedNote(self, result, parent):
        try:
            contents = self.archive_store.read_note_text(result.archive_id, result.note_path)
        except ArchiveError as exc:
            messagebox.showerror('Could not open archived note', str(exc), parent=parent)
            return None

        popup = tk.Toplevel(parent)
        path = ' \u203a '.join(decode_filename(part) for part in Path(result.note_path).parts)
        popup.title(f'Archived note \u2014 {path}')
        popup.geometry('720x500')
        popup.transient(parent)
        preview = ScrollableText(popup, font=self.tkinter_font, padx=10, pady=8)
        preview.pack(fill='both', expand=True, padx=10, pady=10)
        preview.insert('1.0', contents)
        preview.configure(state='disabled')
        ttk.Button(popup, text='Close', command=popup.destroy).pack(anchor='e', padx=10, pady=(0, 10))
        popup.bind('<Escape>', lambda _event: popup.destroy() or 'break')
        preview.focus_set()

    def restoreSelectedArchive(self):
        result = self.selectedArchiveResult()
        if result is None:
            return None
        if not messagebox.askyesno(
            'Restore archived notes?',
            f'Restore "{result.archived_path}" and all notes archived with it?',
        ):
            return None
        try:
            restored_path = self.archive_store.restore(result.archive_id)
        except ArchiveConflictError as exc:
            messagebox.showerror('Restore conflict', str(exc))
            return None
        except (ArchiveError, OSError) as exc:
            messagebox.showerror('Restore failed', str(exc))
            return None

        restored_normalized = self.normalizeNoteOrderPath(restored_path)
        restored_parent = (
            restored_normalized.rsplit('/', 1)[0]
            if '/' in restored_normalized
            else ''
        )
        restored_siblings = self.noteNamesOnDisk(restored_parent)
        self.updateNoteOrdering(
            lambda: self.setParentNoteOrder(restored_parent, restored_siblings)
        )
        self.refreshNodeTrees()
        self.selectNodePath(restored_path, open_document=False)
        self.startArchiveSearch()
        messagebox.showinfo(
            'Archive restored',
            f'Restored "{restored_path}" to the active notebook.',
        )
        return 'break'

    def selectNodePath(self, relative_path, open_document=True):
        """Expand lazy tree levels and select a note by its relative path."""
        normalized_path = os.path.normpath(relative_path)
        if normalized_path in ('', '.'):
            return None

        if not self.pathInTreeView(normalized_path):
            if not open_document:
                return None
            self.selectTreeView(self.all_notes_view)

        scope_parent = os.path.dirname(self.active_tree_view.root_path)
        segments = (os.path.relpath(normalized_path, scope_parent) if scope_parent else normalized_path).split(os.sep)
        parent = ''
        for index, segment in enumerate(segments):
            children = {
                self.nodeDiskName(child): child
                for child in self.tree.get_children(parent)
            }
            if segment not in children:
                if parent:
                    self.populateNodeTree(self.resolveNodePath(self.get_node_path(parent)), parent)
                else:
                    self.populateNodeTree()
                children = {
                    self.nodeDiskName(child): child
                    for child in self.tree.get_children(parent)
                }
            if segment not in children:
                return None
            parent = children[segment]
            if index < len(segments) - 1 and not self.tree.item(parent, 'open'):
                # Loading the whole ancestor branch gives every node at the
                # next level its child placeholders, not only the node on the
                # selected path.  Their disclosure arrows are then available
                # after navigating directly to a search result.
                self.populateNodeTree(
                    self.resolveNodePath(self.get_node_path(parent)),
                    parent,
                )
                self.tree.item(parent, open=True)

        # The levels used to locate the note are lazy-loaded above, but the
        # selected note may still only be a placeholder in its parent.  Load
        # its immediate branch as well so opening a search result gives the
        # note a disclosure arrow without expanding it automatically.
        child_names = self.noteNamesOnDisk(normalized_path)
        if child_names and not self.tree.get_children(parent):
            self.populateNodeTree(self.resolveNodePath(normalized_path), parent)

        self.tree.selection_set(parent)
        self.tree.focus(parent)
        self.tree.see(parent)
        self.selected_node = parent
        if open_document:
            self.tryReadShowRTF(None)
        return parent

    def pathInTreeView(self, relative_path):
        root_path = os.path.normcase(self.active_tree_view.root_path)
        path = os.path.normcase(relative_path)
        return not root_path or path == root_path or path.startswith(root_path + os.sep)
    
    def LogWithDateTime(self, *strstolog: object):
        print(datetime.datetime.now(), ':', *strstolog)

    def saveRTFShortcut(self, event=None):
        self.saveRTF()
        return 'break'

    def undoDocument(self, event=None):
        """Undo the most recent edit in the current document."""
        document = self.active_document
        history_entry = (
            document.formatting_undo_stack[-1]
            if document is not None and document.formatting_undo_stack
            else None
        )
        if (
            document is not None
            and isinstance(history_entry, FormattingHistoryEntry)
            and self.formattingHistoryDigest() == history_entry.text_digest
        ):
            document.formatting_undo_stack.pop()
            self.restoreFormattingHistoryEntry(history_entry, redo=False)
            document.formatting_redo_stack.append(history_entry)
        elif (
            document is not None
            and isinstance(history_entry, HorizontalRuleHistoryEntry)
            and self.formattingHistoryDigest() == history_entry.text_after
        ):
            document.formatting_undo_stack.pop()
            self.restoreHorizontalRuleHistoryEntry(history_entry, redo=False)
            document.formatting_redo_stack.append(history_entry)
        else:
            try:
                self.text.edit_undo()
            except tk.TclError:
                pass
        self.scheduleToolbarStyleUpdate()
        self.scheduleCenteredTextLayoutRefresh()
        self.scheduleTableLayoutRefresh()
        self.scheduleHorizontalRuleLayoutRefresh()
        return 'break'

    def redoDocument(self, event=None):
        """Redo the most recently undone edit in the current document."""
        document = self.active_document
        history_entry = (
            document.formatting_redo_stack[-1]
            if document is not None and document.formatting_redo_stack
            else None
        )
        if (
            document is not None
            and isinstance(history_entry, FormattingHistoryEntry)
            and self.formattingHistoryDigest() == history_entry.text_digest
        ):
            document.formatting_redo_stack.pop()
            self.restoreFormattingHistoryEntry(history_entry, redo=True)
            document.formatting_undo_stack.append(history_entry)
        elif (
            document is not None
            and isinstance(history_entry, HorizontalRuleHistoryEntry)
            and self.formattingHistoryDigest() == history_entry.text_before
        ):
            document.formatting_redo_stack.pop()
            self.restoreHorizontalRuleHistoryEntry(history_entry, redo=True)
            document.formatting_undo_stack.append(history_entry)
        else:
            try:
                self.text.edit_redo()
            except tk.TclError:
                # A new text edit invalidates Tk's redo branch.  Its matching
                # formatting branch must not remain available either.
                if document is not None:
                    document.formatting_redo_stack.clear()
        self.scheduleToolbarStyleUpdate()
        self.scheduleCenteredTextLayoutRefresh()
        self.scheduleTableLayoutRefresh()
        self.scheduleHorizontalRuleLayoutRefresh()
        return 'break'

    def showFontFamilyDialog(self):
        if self.UI_popup is not None:
            self.UI_popup.lift()
            return None

        self.UI_popup = (fontWin := tk.Toplevel(self.window))
        fontWin.title('Font Family')
        fontWin.geometry('320x420')
        fontWin.minsize(240, 260)
        fontWin.wm_protocol('WM_DELETE_WINDOW', self.killUIPopup)
        fontWin.grid_rowconfigure(0, weight=1)
        fontWin.grid_columnconfigure(0, weight=1)

        listFrame = tk.Frame(fontWin)
        listFrame.grid(row=0, column=0, sticky='nsew', padx=8, pady=(8, 4))
        listFrame.grid_rowconfigure(0, weight=1)
        listFrame.grid_columnconfigure(0, weight=1)

        fontList = tk.Listbox(listFrame, exportselection=False)
        fontList.grid(row=0, column=0, sticky='nsew')

        scrollbar = tk.Scrollbar(listFrame, orient='vertical', command=fontList.yview)
        scrollbar.grid(row=0, column=1, sticky='ns')
        fontList.configure(yscrollcommand=scrollbar.set)

        for family in self.font_values:
            fontList.insert('end', family)

        current_family = self.font_family_var.get()
        if current_family in self.font_values:
            current_index = self.font_values.index(current_family)
            fontList.selection_set(current_index)
            fontList.activate(current_index)
            fontList.see(current_index)

        buttonFrame = tk.Frame(fontWin)
        buttonFrame.grid(row=1, column=0, sticky='ew', padx=8, pady=(4, 8))

        def applyFontFamily():
            selection = fontList.curselection()
            if len(selection) == 0:
                return None

            self.font_family_var.set(fontList.get(selection[0]))
            result = self.applySelectedFontFamily()
            self.killUIPopup()
            return result

        tk.Button(buttonFrame, text='Apply', command=applyFontFamily).pack(side='right')
        tk.Button(buttonFrame, text='Cancel', command=self.killUIPopup).pack(side='right', padx=(0, 6))

        fontList.bind('<Double-ButtonRelease-1>', lambda _: applyFontFamily())
        fontList.bind('<Return>', lambda _: applyFontFamily())
        fontList.focus_set()

        return None

    def processActionQueueItem(self):
        try:
            if not self.actionQueue.empty():
                print('')
            while not self.actionQueue.empty():
                itemToRun : PrioritizedItem = cast(PrioritizedItem, self.actionQueue.get_nowait())
                try:
                    self.LogWithDateTime(itemToRun.priority, itemToRun.descr, self.selected_node)
                    itemToRun.item()
                finally:
                    self.actionQueue.task_done()
        finally:
            self._scheduleActionQueueProcessing()

    def _scheduleActionQueueProcessing(self):
        if not self.start_worker:
            return

        try:
            if self.window.winfo_exists():
                self._queue_after_id = self.window.after(
                    self.ACTION_QUEUE_POLL_MS,
                    self.processActionQueueItem,
                )
        except tk.TclError:
            self._queue_after_id = None

    def _node_root_path(self):
        return os.path.abspath(os.path.normpath(self.nodeDir))

    def setActiveNotebook(self, directory):
        self.nodeDir = os.path.join(directory, '')
        self.search_index = NoteSearchIndex(directory)
        self.archive_store = NoteArchiveStore(directory)
        self.note_order = self.loadNoteOrdering()
        raw_wrapping = self.config_dict.get(
            'document_wrapping', self.notebookPreferenceOption('documents'), fallback='{}',
        )
        try:
            wrapping = json.loads(raw_wrapping)
        except ValueError:
            wrapping = {}
        self.wrap_preferences = {
            key: value for key, value in wrapping.items() if isinstance(value, bool)
        } if isinstance(wrapping, dict) else {}

    def updateNotebookTitle(self):
        self.window.title(f'SuperText \u2014 {self._node_root_path()}')

    def chooseNotebook(self):
        directory = filedialog.askdirectory(
            parent=self.window,
            title='Open Notebook',
            initialdir=self._node_root_path(),
            mustexist=True,
        )
        if directory:
            self.openNotebook(directory)

    def openDefaultNotebook(self):
        return self.openNotebook(self.default_node_dir)

    def chooseDefaultNotebook(self):
        directory = filedialog.askdirectory(
            parent=self.window,
            title='Set Default Notebook',
            initialdir=self.default_node_dir,
            mustexist=True,
        )
        if not directory:
            return None

        directory = os.path.abspath(directory)
        constants = self.config_dict['constants']
        previous_default = constants['nodeDir']
        bind_legacy_preferences = 'legacy_node_dir' not in constants
        if bind_legacy_preferences:
            constants['legacy_node_dir'] = self.legacy_notebook_dir
        constants['nodeDir'] = directory
        try:
            self.writeConfig()
        except OSError as exc:
            constants['nodeDir'] = previous_default
            if bind_legacy_preferences:
                del constants['legacy_node_dir']
            messagebox.showerror('Could not set default notebook', str(exc), parent=self.window)
            return None

        self.default_node_dir = directory
        messagebox.showinfo(
            'Default notebook saved',
            f'SuperText will open this notebook at startup.\n\n{directory}',
            parent=self.window,
        )
        return 'break'

    def openNotebook(self, directory):
        directory = os.path.abspath(directory)
        if os.path.normcase(directory) == os.path.normcase(self._node_root_path()):
            return 'break'
        try:
            with os.scandir(directory):
                pass
        except OSError as exc:
            messagebox.showerror('Could not open notebook', str(exc), parent=self.window)
            return None

        self.syncOpenedAttachments()
        if any(doc.path and doc.text.edit_modified() for doc in self.open_documents.values()):
            save_changes = messagebox.askyesnocancel(
                'Save changes?',
                'Save changes to open notes before switching notebooks?',
                parent=self.window,
            )
            if save_changes is None or (save_changes and self.saveModifiedDocuments() is None):
                return None

        self.notebook_generation += 1
        self.cancelPendingNodePreview()
        self.cancelFormatPainter()
        self.cancelMoveNode()
        self.cancelInlineRename()
        self.killUIPopup()
        self.closeSearchDialog()
        self.closeArchiveDialog()
        if self.document_find is not None and self.document_find.exists():
            self.document_find.close()
        self.document_find = None
        for document_id in list(self.open_documents):
            self.closeDocument(document_id, force=True, create_placeholder=False)

        self.setActiveNotebook(directory)
        self.createDocumentTab(view=self.all_notes_view)
        self.all_notes_view.needs_refresh = False
        self.selectTreeView(self.all_notes_view)
        for view in list(self.tree_views.values()):
            if view is not self.all_notes_view:
                self.removeTreeView(view)
        self.activateMainEditor()
        self.populateNodeTree()
        self.treeOpenClose(None)
        self.tree.widget.xview_moveto(0)
        self.tree.widget.yview_moveto(0)
        self.updateNotebookTitle()
        return 'break'

    def queueNotebookAction(self, priority, callback, *args):
        generation = self.notebook_generation

        def run():
            if self.notebook_generation == generation:
                callback(*args)

        self.actionQueue.put(PrioritizedItem(priority, run, callback.__name__))

    def notebookPreferenceOption(self, option):
        """Keep the original notebook's INI keys and scope other notebooks by path."""
        root = os.path.normcase(self._node_root_path())
        if root == os.path.normcase(self.legacy_notebook_dir):
            return option
        root_key = hashlib.sha256(os.fsencode(root)).hexdigest()
        return f'{option}-{root_key}'

    def normalizeNoteOrderPath(self, relative_path):
        """Use portable forward-slash keys for parent paths in the config."""
        normalized = os.path.normpath(str(relative_path or ''))
        if normalized in ('', '.'):
            return ''
        return normalized.replace(os.sep, '/')

    def loadNoteOrdering(self):
        """Load per-parent sibling lists, ignoring malformed optional data."""
        raw_order = self.config_dict.get(
            'note_order', self.notebookPreferenceOption('parents'), fallback='{}',
        )
        try:
            stored_order = json.loads(raw_order)
        except (TypeError, ValueError):
            return {}
        if not isinstance(stored_order, dict):
            return {}

        note_order = {}
        for parent_path, names in stored_order.items():
            if not isinstance(parent_path, str) or not isinstance(names, list):
                continue
            unique_names = []
            for name in names:
                if isinstance(name, str) and name not in unique_names:
                    unique_names.append(name)
            if unique_names:
                note_order[self.normalizeNoteOrderPath(parent_path)] = unique_names
        return note_order

    def saveNoteOrdering(self):
        """Atomically persist note ordering without introducing another file format."""
        if not self.config_dict.has_section('note_order'):
            self.config_dict.add_section('note_order')
        stored_order = {
            parent: names
            for parent, names in sorted(self.note_order.items())
            if names
        }
        self.config_dict.set(
            'note_order',
            self.notebookPreferenceOption('parents'),
            json.dumps(stored_order, ensure_ascii=False, separators=(',', ':')),
        )
        self.writeConfig()

    def writeConfig(self):
        config_directory = os.path.dirname(self.configFile) or os.curdir
        descriptor, temporary_path = tempfile.mkstemp(
            prefix='.supertext-',
            suffix='.ini',
            dir=config_directory,
            text=True,
        )
        os.close(descriptor)
        try:
            with open(temporary_path, 'w', encoding='utf-8') as config_file:
                self.config_dict.write(config_file)
            os.replace(temporary_path, self.configFile)
        finally:
            if os.path.exists(temporary_path):
                try:
                    os.remove(temporary_path)
                except OSError:
                    pass

    def updateNoteOrdering(self, update):
        """Apply and save an ordering update, rolling memory back on failure."""
        previous_order = {
            parent: list(names)
            for parent, names in self.note_order.items()
        }
        update()
        try:
            self.saveNoteOrdering()
        except OSError as exc:
            self.note_order = previous_order
            messagebox.showerror(
                'Could not save note order',
                f'The note order could not be saved: {exc}',
            )
            return False
        return True

    def orderedNoteNames(self, parent_path, names):
        """Return current sibling names in saved order, then new names alphabetically."""
        current_names = list(dict.fromkeys(names))
        current_set = set(current_names)
        configured = self.note_order.get(
            self.normalizeNoteOrderPath(parent_path),
            [],
        )
        ordered = [name for name in configured if name in current_set]
        ordered_set = set(ordered)
        ordered.extend(sorted(
            (name for name in current_names if name not in ordered_set),
            key=lambda name: (name.casefold(), name),
        ))
        return ordered

    def noteNamesOnDisk(self, parent_path):
        parent_directory = (
            self.resolveNodePath(parent_path)
            if parent_path
            else self._node_root_path()
        )
        names = [
            os.path.splitext(os.path.basename(path))[0]
            for path in glob.glob(os.path.join(glob.escape(parent_directory), '*.rtf'))
        ]
        return self.orderedNoteNames(parent_path, names)

    def setParentNoteOrder(self, parent_path, names):
        key = self.normalizeNoteOrderPath(parent_path)
        unique_names = list(dict.fromkeys(names))
        if unique_names:
            self.note_order[key] = unique_names
        else:
            self.note_order.pop(key, None)

    def persistSiblingOrder(self, parent_node):
        parent_path = self.get_node_path(parent_node) if parent_node else ''
        names = [
            self.nodeDiskName(child)
            for child in self.tree.get_children(parent_node)
        ]
        return self.updateNoteOrdering(
            lambda: self.setParentNoteOrder(parent_path, names)
        )

    def removeNodeFromOrdering(self, relative_path, keep_descendants=False):
        normalized_path = self.normalizeNoteOrderPath(relative_path)
        parent_path, node_name = (
            normalized_path.rsplit('/', 1)
            if '/' in normalized_path
            else ('', normalized_path)
        )
        remaining_names = self.noteNamesOnDisk(parent_path)

        def update():
            self.setParentNoteOrder(
                parent_path,
                [name for name in remaining_names if name != node_name],
            )
            if not keep_descendants:
                descendant_prefix = normalized_path + '/'
                for key in list(self.note_order):
                    if key == normalized_path or key.startswith(descendant_prefix):
                        self.note_order.pop(key, None)

        return self.updateNoteOrdering(update)

    def remapNodeOrdering(
        self,
        old_path,
        new_path,
        old_sibling_names,
        new_sibling_names,
    ):
        """Preserve a node's position and all child order when its path changes."""
        old_normalized = self.normalizeNoteOrderPath(old_path)
        new_normalized = self.normalizeNoteOrderPath(new_path)
        old_parent, old_name = (
            old_normalized.rsplit('/', 1)
            if '/' in old_normalized
            else ('', old_normalized)
        )
        new_parent, new_name = (
            new_normalized.rsplit('/', 1)
            if '/' in new_normalized
            else ('', new_normalized)
        )

        def update():
            if old_parent == new_parent:
                renamed_siblings = [
                    new_name if name == old_name else name
                    for name in old_sibling_names
                ]
                self.setParentNoteOrder(old_parent, renamed_siblings)
            else:
                self.setParentNoteOrder(
                    old_parent,
                    [name for name in old_sibling_names if name != old_name],
                )
                destination_names = [
                    name for name in new_sibling_names
                    if name not in (old_name, new_name)
                ]
                destination_names.append(new_name)
                self.setParentNoteOrder(new_parent, destination_names)

            descendant_prefix = old_normalized + '/'
            remapped = {}
            for key, names in list(self.note_order.items()):
                if key == old_normalized or key.startswith(descendant_prefix):
                    suffix = key[len(old_normalized):]
                    remapped[new_normalized + suffix] = names
                    self.note_order.pop(key, None)
            self.note_order.update(remapped)

        return self.updateNoteOrdering(update)

    def resolveNodePath(self, relative_path):
        root = self._node_root_path()
        candidate = os.path.abspath(os.path.normpath(os.path.join(root, relative_path)))

        try:
            common_path = os.path.commonpath([root, candidate])
        except ValueError as exc:
            raise ValueError("Node path must stay inside the node directory") from exc

        if os.path.normcase(common_path) != os.path.normcase(root):
            raise ValueError("Node path must stay inside the node directory")

        return candidate
        

    def getNodePathLength(self, node):
        if not node:
            return 0
        depth = 1
        parent = self.get_node_parent(node)
        while parent:
            depth += 1
            parent = self.get_node_parent(parent)
        return self.tkinter_font.measure(self.tree.item(node, 'text')) + depth * 20 + 5
    
    def lazyloadNodes(self, event):
        if event is not None and event.widget is not self.tree.widget:
            return None
        node = self.tree.focus()
        if node:
            self.populateNodeTree(self.resolveNodePath(self.get_node_path(node)), node)

    # lazy unloading counterpart, for saving memory on large notebooks
    def lazyUnloadNodes(self, event):
        if event is not None and event.widget is not self.tree.widget:
            return None
        node = self.tree.focus()
        if not node:
            return None
        # do the children so dropdown is still there
        for child in self.tree.get_children(node):
            self.tree.delete(*self.tree.get_children(child)) # clear tree from unloading node

    # go through the entire tree, finding the longest element in it
    # only recurse in "open" entries of the treeview, which will also save performance
    def visit_whole_tree(self, node):
        biggest_width = self.getNodePathLength(node)
        
        for n in self.tree.get_children(node):
            if self.tree.item(n, 'open'):
                biggest_child_width = self.visit_whole_tree(n)
                if biggest_width < biggest_child_width:
                    biggest_width = biggest_child_width
            else:
                item_width = self.getNodePathLength(n)
                if biggest_width < item_width:
                    biggest_width = item_width
        
        return biggest_width
    
    def treeOpenClose(self, event):
        if event is not None and event.widget is not self.tree.widget:
            return None
        self.selected_node = self.tree.selection()[0] if len(self.tree.selection()) != 0 else ''
        biggest_node_width = self.visit_whole_tree('')
        # set the treeview tree column to the width of the biggest entry
        # do not stretch so the tree is forced to expand the column outside its maximum width of the frame
        # which gives a horizontal scrollbar
        self.tree.column('#0', width=biggest_node_width if biggest_node_width > 45 else 45, stretch=False)

    def defaultTextStyle(self):
        return {
            "font_family": self.DEFAULT_FONT_FAMILY,
            "font_size": self.DEFAULT_FONT_SIZE,
            "color": self.DEFAULT_TEXT_COLOR,
            "highlight": None,
            "bold": False,
            "italic": False,
            "underline": False,
            "alignment": "left",
        }

    def normalizeAlignment(self, alignment):
        if alignment == "center":
            return "center"
        return "left"

    def normalizeColor(self, color):
        if color in (None, "", "default"):
            return self.DEFAULT_TEXT_COLOR

        color = color.strip()
        if re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            return color.lower()

        try:
            red, green, blue = self.window.winfo_rgb(color)
        except tk.TclError:
            return self.DEFAULT_TEXT_COLOR

        return f"#{red // 256:02x}{green // 256:02x}{blue // 256:02x}"

    def _style_key(self, style):
        return (
            style.get("font_family", self.DEFAULT_FONT_FAMILY),
            int(style.get("font_size", self.DEFAULT_FONT_SIZE)),
            self.normalizeColor(style.get("color", self.DEFAULT_TEXT_COLOR)),
            bool(style.get("bold", False)),
            bool(style.get("italic", False)),
            self.normalizeAlignment(style.get("alignment", "left")),
            bool(style.get("underline", False)),
            self.normalizeColor(style.get("highlight")),
        )

    def getStyleTag(self, style):
        key = self._style_key(style)
        if key == self._style_key(self.defaultTextStyle()):
            return None

        if key in self.style_tag_names:
            return self.style_tag_names[key]

        tag = f"{self.FORMAT_TAG_PREFIX}{self.style_tag_counter}"
        self.style_tag_counter += 1
        self.style_tag_names[key] = tag
        self.style_tags[tag] = {
            "font_family": key[0],
            "font_size": key[1],
            "color": key[2],
            "bold": key[3],
            "italic": key[4],
            "alignment": key[5],
            "underline": key[6],
            "highlight": key[7],
        }

        font_style_parts = []
        if key[3]:
            font_style_parts.append("bold")
        if key[4]:
            font_style_parts.append("italic")

        if font_style_parts:
            tag_options: dict[str, Any] = {
                "font": (key[0], key[1], " ".join(font_style_parts))
            }
        else:
            tag_options = {"font": (key[0], key[1])}

        if key[2] is not None:
            tag_options["foreground"] = key[2]
        if key[6]:
            tag_options["underline"] = True
        if key[7] is not None:
            tag_options["background"] = key[7]
        self.text.tag_configure(tag, **tag_options)
        if key[7] is not None:
            self.text.widget.tag_raise('sel')

        return tag

    def getTextStyleAt(self, index):
        style = self.defaultTextStyle()
        for tag in self.text.tag_names(index):
            if tag in self.style_tags:
                style.update(self.style_tags[tag])
        return style

    def indexHasAlignmentPadding(self, index):
        return any(
            self.isAlignmentPaddingTag(tag)
            for tag in self.text.tag_names(index)
        )

    def nextNonPaddingIndex(self, index):
        current = self.text.index(index)
        line_end = self.text.index(f'{current} lineend')
        while self.text.compare(current, '<', line_end):
            if not self.indexHasAlignmentPadding(current):
                return current
            current = self.text.index(f'{current}+1c')
        return self.text.index(index)

    def getToolbarStyleIndex(self):
        if self.text.tag_ranges('sel'):
            return self.text.index('sel.first')

        index = self.text.index('insert')
        if self.text.compare(index, '==', f'{index} linestart'):
            return self.nextNonPaddingIndex(index)

        if self.text.compare(index, '>', '1.0'):
            previous_index = self.text.index(f'{index}-1c')
            if self.indexHasAlignmentPadding(previous_index):
                return self.nextNonPaddingIndex(index)
            index = previous_index
        elif self.text.compare(index, '>=', 'end'):
            index = self.text.index('end-1c')

        if self.indexHasAlignmentPadding(index):
            return self.nextNonPaddingIndex(index)

        return index

    def setToolbarStyleVars(self, style):
        self.font_family_var.set(style["font_family"])
        self.font_size_var.set(style["font_size"])
        self.bold_menu_var.set(style["bold"])
        self.italic_menu_var.set(style["italic"])
        self.underline_menu_var.set(style["underline"])
        self.center_menu_var.set(style["alignment"] == "center")
        ribbon = self.activeFormattingRibbon()
        if ribbon is not None:
            ribbon.set_style(style)

    def activeFormattingRibbon(self):
        document = self.active_document
        if document is None:
            return None
        if document.window is not None:
            return document.ribbon
        if document.tree_view.note_tabs.select() == document.tab_id:
            return document.tree_view.ribbon
        return None

    def currentFormattingStyle(self):
        if self.text.tag_ranges('sel'):
            return self.getTextStyleAt('sel.first')
        return self.typing_style

    def setTypingStyleProperty(self, property_name, value):
        self.typing_style = {**self.defaultTextStyle(), **self.typing_style}
        self.typing_style[property_name] = value
        if property_name in {"color", "highlight"}:
            self.typing_style[property_name] = self.normalizeColor(value)
        elif property_name == "alignment":
            self.typing_style[property_name] = self.normalizeAlignment(value)

        self.setToolbarStyleVars(self.typing_style)
        return 'break'

    def textStyleFont(self, style):
        font_style_parts = []
        if style.get("bold", False):
            font_style_parts.append("bold")
        if style.get("italic", False):
            font_style_parts.append("italic")

        font_args = (
            style.get("font_family", self.DEFAULT_FONT_FAMILY),
            int(style.get("font_size", self.DEFAULT_FONT_SIZE)),
        )
        if font_style_parts:
            font_args += (" ".join(font_style_parts),)

        return font.Font(font=font_args)

    def centeredLineContentWidth(self, line_start, line_end):
        width = 0
        current = line_start
        font_cache = {}
        while self.text.compare(current, '<', line_end):
            next_index = self.text.index(f'{current}+1c')
            if self.indexHasAlignmentPadding(current):
                current = next_index
                continue

            char = self.text.get(current, next_index)
            style = self.getTextStyleAt(current)
            key = self._style_key(style)
            if key not in font_cache:
                font_cache[key] = self.textStyleFont(style)
            width += font_cache[key].measure(char)
            current = next_index
        return width

    def centeredLinePadding(self, line_start, line_end, text_width):
        content_width = self.centeredLineContentWidth(line_start, line_end)
        space_width = max(1, self.tkinter_font.measure(' '))
        padding_width = max(0, (text_width - content_width) // 2)
        return ' ' * (padding_width // space_width)

    def lineHasCenteredText(self, line_start, line_end):
        current = line_start
        while self.text.compare(current, '<', line_end):
            if self.getTextStyleAt(current).get("alignment") == "center":
                return True
            current = self.text.index(f'{current}+1c')
        return False

    def hasCenteredStyleRanges(self):
        return any(
            style.get("alignment") == "center" and self.text.tag_ranges(tag)
            for tag, style in self.style_tags.items()
        )

    def isAlignmentPaddingTag(self, tag):
        return tag.startswith(self.ALIGNMENT_TAG_PREFIX)

    def removeCenteredTextPadding(self):
        for tag in list(self.text.tag_names()):
            if not self.isAlignmentPaddingTag(tag):
                continue

            ranges = list(self.text.tag_ranges(tag))
            for start, finish in reversed(list(zip(ranges[0::2], ranges[1::2]))):
                self.text.delete(start, finish)
            self.text.tag_remove(tag, '1.0', 'end')

    def centeredLinePaddingRange(self, line_start):
        for tag in self.text.tag_names(line_start):
            if not self.isAlignmentPaddingTag(tag):
                continue

            ranges = list(self.text.tag_ranges(tag))
            if len(ranges) >= 2:
                return tag, ranges[0], ranges[1]

        return None, None, None

    def removeCenteredLinePadding(self, line_start):
        tag, start, finish = self.centeredLinePaddingRange(line_start)
        if tag is None:
            return None

        self.text.delete(start, finish)
        self.text.tag_remove(tag, '1.0', 'end')
        return None

    def setCenteredLinePadding(self, line_start, padding, tag):
        existing_tag, start, finish = self.centeredLinePaddingRange(line_start)
        existing_padding = ''
        if existing_tag is not None:
            existing_padding = self.text.get(start, finish)

        if existing_padding == padding:
            return None

        if existing_tag is not None:
            self.text.delete(start, finish)
            self.text.tag_remove(existing_tag, '1.0', 'end')

        if len(padding) == 0:
            return None

        self.text.insert(line_start, padding)
        self.text.tag_add(tag, line_start, f'{line_start}+{len(padding)}c')
        for style_tag in list(self.style_tags):
            self.text.tag_remove(style_tag, line_start, f'{line_start}+{len(padding)}c')

        return None

    def scheduleCenteredTextLayoutRefresh(self, event=None):
        if self.center_layout_after_id is None:
            self.center_layout_after_id = self.window.after_idle(
                self.runScheduledCenteredTextLayoutRefresh
            )
        return None

    def cancelScheduledCenteredTextLayoutRefresh(self, event=None):
        if self.center_layout_after_id is not None:
            try:
                self.window.after_cancel(self.center_layout_after_id)
            except tk.TclError:
                pass
            self.center_layout_after_id = None

        return None

    def runScheduledCenteredTextLayoutRefresh(self):
        self.center_layout_after_id = None
        return self.refreshCenteredTextLayout()

    def refreshCenteredTextLayout(self):
        self.cancelScheduledCenteredTextLayoutRefresh()
        was_modified = bool(self.text.edit_modified())

        if not self.hasCenteredStyleRanges():
            self.removeCenteredTextPadding()
            self.text.edit_modified(was_modified)
            return None

        self.text.update_idletasks()
        text_width = max(1, self.text.winfo_width() - 6)
        last_line = int(self.text.index('end-1c').split('.')[0])
        refreshed_padding_tags = set()

        for line_number in range(1, last_line + 1):
            line_start = f'{line_number}.0'
            line_end = f'{line_number}.end'
            if not self.lineHasCenteredText(line_start, line_end):
                self.removeCenteredLinePadding(line_start)
                continue

            padding = self.centeredLinePadding(line_start, line_end, text_width)
            tag = f'{self.ALIGNMENT_TAG_PREFIX}{line_number}'
            refreshed_padding_tags.add(tag)
            self.setCenteredLinePadding(line_start, padding, tag)

        for tag in list(self.text.tag_names()):
            if self.isAlignmentPaddingTag(tag) and tag not in refreshed_padding_tags:
                ranges = list(self.text.tag_ranges(tag))
                for start, finish in reversed(list(zip(ranges[0::2], ranges[1::2]))):
                    self.text.delete(start, finish)
                self.text.tag_remove(tag, '1.0', 'end')

        self.text.edit_modified(was_modified)
        return None

    def scheduleToolbarStyleUpdate(self, event=None):
        if self.toolbar_style_after_id is None:
            self.toolbar_style_after_id = self.window.after_idle(
                self.runScheduledToolbarStyleUpdate
            )
        return None

    def cancelScheduledToolbarStyleUpdate(self, event=None):
        if self.toolbar_style_after_id is not None:
            try:
                self.window.after_cancel(self.toolbar_style_after_id)
            except tk.TclError:
                pass
            self.toolbar_style_after_id = None
        return None

    def runScheduledToolbarStyleUpdate(self):
        self.toolbar_style_after_id = None
        return self.updateToolbarStyleFromSelection()

    def updateToolbarStyleFromSelection(self):
        style = self.getTextStyleAt(self.getToolbarStyleIndex())

        # A selection describes text that already exists; inspecting or
        # formatting it must not change the style used for subsequently typed
        # text.  Otherwise, for example, underlining a selected bold word also
        # leaves underline enabled when the user later starts another bold
        # word.  Cursor movement (with no selection) still adopts the nearby
        # style as the insertion style.
        if not self.text.tag_ranges('sel'):
            self.typing_style = style.copy()

        self.setToolbarStyleVars(style)

        return None

    def insertStyledText(self, index, text, style):
        tag = self.getStyleTag(style)
        if tag is None:
            # Keep Tk's surrounding non-formatting tags, but apply the requested
            # default style even when inserting inside a formatted run.
            insertion = self.text.index(index)
            if self.text.compare(insertion, '==', 'end'):
                insertion = self.text.index('end-1c')
            left_tags = self.text.tag_names(f'{insertion}-1c') if insertion != '1.0' else ()
            inherited_tags = tuple(name for name in self.text.tag_names(insertion)
                                   if name in left_tags and name not in self.style_tags)
            self.text.insert(index, text, inherited_tags)
        else:
            self.text.insert(index, text, (tag,))
        self.scheduleCenteredTextLayoutRefresh()
        self.scheduleTableLayoutRefresh()

    def typedCharacterFromEvent(self, event):
        control_is_held = bool(event.state & 0x0004)
        # Aqua Tk maps Command to Mod1.  Ignore it here just as we ignore
        # Control elsewhere, otherwise an unhandled Command shortcut can also
        # insert its printable key into the document.
        command_is_held = self.is_macos and bool(event.state & 0x0008)
        if control_is_held or command_is_held:
            return None

        if event.keysym == 'Return':
            return '\n'

        if event.keysym == 'Tab':
            return '\t'

        if len(event.char) == 0 or ord(event.char[0]) < 32:
            return None

        return event.char

    def insertTypedText(self, text):
        if self.text.tag_ranges('sel'):
            self.text.delete('sel.first', 'sel.last')

        self.insertStyledText('insert', text, self.typing_style)
        self.text.see('insert')
        self.updateToolbarStyleFromSelection()
        return 'break'

    def insertTypedTextWithCurrentStyle(self, event):
        text = self.typedCharacterFromEvent(event)
        if text is None:
            return None
        if text == '\n' and not (event.state & 0x0001):
            if self.continueList() == 'break':
                return 'break'

        return self.insertTypedText(text)

    def listMarkerAt(self, index):
        """Return the marker position and glyph for a paragraph in a list."""
        start = self.nextNonPaddingIndex(f'{index} linestart')
        prefix = self.text.get(start, f'{start}+2c')
        if prefix in (self.BULLET + ' ', self.UNCHECKED_BOX + ' ', self.CHECKED_BOX + ' '):
            return start, prefix[0]
        return start, ''

    def toggleBulletedList(self):
        return self.toggleList(self.BULLET)

    def toggleChecklist(self):
        return self.toggleList(self.UNCHECKED_BOX)

    def toggleList(self, marker):
        """Apply, convert, or remove list markers without rewriting item contents."""
        if not self.openFile:
            return None
        selection = self.selectedTextRange(show_error=False)
        start, finish = selection or ('insert', 'insert')
        items = [self.listMarkerAt(line) for line, _end in self.selectionLineRanges(start, finish)]
        matching = (marker,) if marker == self.BULLET else (self.UNCHECKED_BOX, self.CHECKED_BOX)
        remove = all(current in matching for _, current in items)

        widget = self.text.widget
        autoseparators = widget.cget('autoseparators')
        self.text.edit_separator()
        widget.configure(autoseparators=False)
        try:
            for index, current in items:
                if remove:
                    self.text.delete(index, f'{index}+2c')
                elif current not in matching:
                    end = f'{index}+2c' if current else index
                    style = self.typing_style if self.text.compare(index, '==', f'{index} lineend') else self.getTextStyleAt(index)
                    tag = self.getStyleTag(style)
                    widget.replace(index, end, marker + ' ', (tag,) if tag else ())
            if selection is None and not remove and self.text.compare('insert', '<', f'{items[0][0]}+2c'):
                self.text.mark_set('insert', f'{items[0][0]}+2c')
        finally:
            widget.configure(autoseparators=autoseparators)
            self.text.edit_separator()
        return self.finishListEdit()

    def continueList(self):
        if not self.openFile or self.text.tag_ranges('sel'):
            return None
        start, marker = self.listMarkerAt('insert')
        end = f'{start}+2c'
        if not marker or self.text.compare('insert', '<', end):
            return None

        self.text.edit_separator()
        if self.text.compare(end, '==', 'insert lineend'):
            self.text.delete(start, end)
        else:
            next_marker = self.BULLET if marker == self.BULLET else self.UNCHECKED_BOX
            self.insertStyledText('insert', '\n' + next_marker + ' ', self.typing_style)
            self.text.see('insert')
        self.text.edit_separator()
        return self.finishListEdit()

    def removeListMarkerFromKey(self, event):
        if not self.openFile or self.text.tag_ranges('sel'):
            return None
        start, marker = self.listMarkerAt('insert')
        end = f'{start}+2c'
        if not marker or not self.text.compare('insert', '==', end):
            return None
        self.text.edit_separator()
        self.text.delete(start, end)
        self.text.edit_separator()
        return self.finishListEdit()

    def toggleChecklistItem(self, event=None, index='insert'):
        if not self.openFile:
            return None
        start, marker = self.listMarkerAt(index)
        if marker not in (self.UNCHECKED_BOX, self.CHECKED_BOX):
            return None
        replacement = self.CHECKED_BOX if marker == self.UNCHECKED_BOX else self.UNCHECKED_BOX
        tags = tuple(tag for tag in self.text.tag_names(start) if tag != 'sel')
        self.text.edit_separator()
        self.text.widget.replace(start, f'{start}+1c', replacement, tags)
        self.text.edit_separator()
        return self.finishListEdit()

    def checklistItemAtPoint(self, x, y):
        start, marker = self.listMarkerAt(f'@{x},{y}')
        if marker in (self.UNCHECKED_BOX, self.CHECKED_BOX):
            bounds = self.text.bbox(start)
            if bounds is not None:
                left, top, width, height = bounds
                if left <= x < left + width and top <= y < top + height:
                    return start
        return None

    def clickChecklistItem(self, event):
        if self.text.widget is not event.widget or event.state & 0x0001:
            return None
        index = self.checklistItemAtPoint(event.x, event.y)
        if index is not None:
            self.text.focus_set()
            return self.toggleChecklistItem(index=index)
        return None

    def finishListEdit(self):
        self.markCurrentDocumentModified()
        self.updateToolbarStyleFromSelection()
        self.scheduleCenteredTextLayoutRefresh()
        self.scheduleTableLayoutRefresh()
        return 'break'

    def removeStyleTags(self, start, finish):
        for tag in list(self.style_tags):
            self.text.tag_remove(tag, start, finish)

    def formattingHistoryDigest(self) -> bytes:
        """Identify the text state without retaining a note copy per undo entry."""
        text = self.text.get('1.0', 'end-1c')
        return hashlib.sha256(text.encode('utf-8', errors='surrogatepass')).digest()

    def captureStyleRuns(self, start: str, finish: str) -> list[StyleRun]:
        """Capture complete styles in a range as compact, index-based runs."""
        start = self.text.index(start)
        finish = self.text.index(finish)
        if not self.text.compare(start, '<', finish):
            return []
        boundaries = dict.fromkeys(index for _, tag, index in self.text.dump(start, finish, tag=True)
                                  if tag in self.style_tags and index not in (start, finish))
        runs: list[StyleRun] = []
        run_start = start
        run_style = self.getTextStyleAt(start)
        for index in boundaries:
            style = self.getTextStyleAt(index)
            if style != run_style:
                runs.append((run_start, index, run_style))
                run_start, run_style = index, style
        runs.append((run_start, finish, run_style))
        return runs

    def styleRunsEqual(
        self,
        first: list[StyleRun],
        second: list[StyleRun],
    ) -> bool:
        if len(first) != len(second):
            return False
        return all(
            start_a == start_b
            and finish_a == finish_b
            and self._style_key(style_a) == self._style_key(style_b)
            for (start_a, finish_a, style_a), (start_b, finish_b, style_b)
            in zip(first, second)
        )

    def recordFormattingHistory(
        self,
        start: str,
        finish: str,
        before: list[StyleRun],
        modified_before: bool,
    ) -> None:
        """Add a completed tag-only change to the active tab's undo history."""
        document = self.active_document
        if document is None or document.loading:
            return None

        after = self.captureStyleRuns(start, finish)
        if self.styleRunsEqual(before, after):
            return None

        document.formatting_undo_stack.append(FormattingHistoryEntry(
            start=self.text.index(start),
            finish=self.text.index(finish),
            before=before,
            after=after,
            text_digest=self.formattingHistoryDigest(),
            baseline_hash=document.content_hash,
            modified_before=modified_before,
            modified_after=bool(self.text.edit_modified()),
        ))
        document.formatting_redo_stack.clear()
        return None

    def restoreStyleRuns(
        self,
        start: str,
        finish: str,
        runs: list[StyleRun],
    ) -> None:
        self.removeStyleTags(start, finish)
        for run_start, run_finish, style in runs:
            tag = self.getStyleTag(style)
            if tag is not None:
                self.text.tag_add(tag, run_start, run_finish)

    def restoreDocumentModifiedState(self, fallback_modified: bool, baseline_hash: str) -> None:
        """Update dirty state after replaying an application-managed edit."""
        modified = fallback_modified
        document = self.active_document
        # Before any intervening save, the recorded flags also work for notes
        # whose original RTF differs from the editor's normalized serialization.
        if (document is not None and document.path and document.content_hash
                and document.content_hash != baseline_hash):
            current_hash = self.documentContentHash(
                self.convertToRTF('1.0', 'end')
            )
            modified = current_hash != document.content_hash
        self.text.edit_modified(modified)
        if document is not None:
            document.dirty = bool(modified and document.path)
            self.updateDocumentTabTitle(document)

    def restoreFormattingHistoryEntry(
        self,
        entry: FormattingHistoryEntry,
        redo: bool,
    ) -> None:
        """Replay one formatting entry without creating another history item."""
        self.restoreStyleRuns(
            entry.start,
            entry.finish,
            entry.after if redo else entry.before,
        )
        modified = entry.modified_after if redo else entry.modified_before
        self.restoreDocumentModifiedState(modified, entry.baseline_hash)
        self.scheduleCenteredTextLayoutRefresh()
        self.scheduleTableLayoutRefresh()
        return None

    def selectedTextRange(self, show_error=True):
        if not self.text.tag_ranges('sel'):
            if show_error:
                messagebox.showerror('No text selected', 'Select text before applying formatting')
            return None

        return self.text.index('sel.first'), self.text.index('sel.last')

    def applyStylePropertyToRange(
        self,
        start,
        finish,
        property_name,
        value,
        record_history=True,
    ):
        start = self.text.index(start)
        finish = self.text.index(finish)
        modified_before = bool(self.text.edit_modified())
        before = self.captureStyleRuns(start, finish)
        updated = [(first, last, {**style, property_name: value}) for first, last, style in before]
        self.restoreStyleRuns(start, finish, updated)

        self.markCurrentDocumentModified()
        if record_history:
            self.recordFormattingHistory(start, finish, before, modified_before)
        self.scheduleCenteredTextLayoutRefresh()
        self.scheduleTableLayoutRefresh()
        return 'break'

    def applyStylePropertyToSelection(self, property_name, value):
        selected_range = self.selectedTextRange(show_error=False)
        if selected_range is None:
            return self.setTypingStyleProperty(property_name, value)

        result = self.applyStylePropertyToRange(
            selected_range[0],
            selected_range[1],
            property_name,
            value,
        )
        self.updateToolbarStyleFromSelection()
        return result

    def applyStyleToRange(self, start, finish, style):
        """Replace every text-format property in a range with one style."""
        if not self.text.compare(start, '<', finish):
            return None

        start = self.text.index(start)
        finish = self.text.index(finish)
        modified_before = bool(self.text.edit_modified())
        before = self.captureStyleRuns(start, finish)
        normalized_style = {**self.defaultTextStyle(), **style}
        normalized_style["color"] = self.normalizeColor(normalized_style["color"])
        normalized_style["highlight"] = self.normalizeColor(normalized_style["highlight"])
        normalized_style["alignment"] = self.normalizeAlignment(
            normalized_style["alignment"]
        )
        self.removeStyleTags(start, finish)
        tag = self.getStyleTag(normalized_style)
        if tag is not None:
            self.text.tag_add(tag, start, finish)

        self.markCurrentDocumentModified()
        self.recordFormattingHistory(start, finish, before, modified_before)
        self.scheduleCenteredTextLayoutRefresh()
        self.scheduleTableLayoutRefresh()
        return 'break'

    def activateFormatPainter(self, event=None):
        """Capture the complete style at the insertion cursor for one use."""
        self.format_painter_style = self.getTextStyleAt(
            self.getToolbarStyleIndex()
        ).copy()
        self.format_painter_document = self.active_document
        self.format_painter_source_selection = self.selectedTextRange(
            show_error=False
        )
        self.format_painter_menu_var.set(True)
        self.configureTextCursor(self.FORMAT_PAINTER_CURSOR)
        return 'break'

    def cancelFormatPainter(self, event=None):
        was_active = self.format_painter_style is not None
        self.format_painter_style = None
        self.format_painter_document = None
        self.format_painter_source_selection = None
        if hasattr(self, 'format_painter_menu_var'):
            self.format_painter_menu_var.set(False)
        if was_active and hasattr(self, 'text'):
            self.configureTextCursor(self.TEXT_CURSOR)
        return 'break' if was_active else None

    def toggleFormatPainter(self, event=None):
        if self.format_painter_style is not None:
            return self.cancelFormatPainter(event)
        return self.activateFormatPainter(event)

    def applyFormatPainterToSelection(self, event=None):
        """Apply a captured style after the user completes a selection."""
        style = self.format_painter_style
        if style is None:
            return None
        if self.format_painter_document is not self.active_document:
            return self.cancelFormatPainter()

        selected_range = self.selectedTextRange(show_error=False)
        if selected_range is None:
            return None
        if selected_range == self.format_painter_source_selection:
            return None

        result = self.applyStyleToRange(
            selected_range[0],
            selected_range[1],
            style,
        )
        self.cancelFormatPainter()
        self.updateToolbarStyleFromSelection()
        return None if event is not None else result

    def applyFormatPainterAfterKeySelection(self, event):
        """Finish keyboard-driven highlighting when its keys are released."""
        if self.format_painter_style is None or not self.text.tag_ranges('sel'):
            return None

        if event.keysym in {'Shift_L', 'Shift_R'}:
            return self.applyFormatPainterToSelection(event)

        shift_is_held = bool(event.state & 0x0001)
        if shift_is_held:
            return None
        return self.applyFormatPainterToSelection(event)

    def selectionAllHasStyleProperty(self, start, finish, property_name, value):
        current = start
        while self.text.compare(current, '<', finish):
            if self.getTextStyleAt(current).get(property_name) != value:
                return False
            current = self.text.index(f'{current}+1c')

        return True

    def selectionLineRanges(self, start, finish):
        last = finish
        if self.text.compare(last, '>', start) and self.text.compare(
            last,
            '==',
            f'{last} linestart',
        ):
            last = self.text.index(f'{last}-1c')

        line_number = int(self.text.index(f'{start} linestart').split('.')[0])
        last_line_number = int(self.text.index(f'{last} linestart').split('.')[0])
        return [
            (f'{line}.0', f'{line}.end')
            for line in range(line_number, last_line_number + 1)
        ]

    def lineRangesAllHaveStyleProperty(self, line_ranges, property_name, value):
        for line_start, line_end in line_ranges:
            if self.text.compare(line_start, '==', line_end):
                return False
            if not self.selectionAllHasStyleProperty(
                line_start,
                line_end,
                property_name,
                value,
            ):
                return False
        return True

    def toggleStylePropertyForSelection(self, property_name):
        selected_range = self.selectedTextRange(show_error=False)
        if selected_range is None:
            new_value = not bool(self.typing_style.get(property_name, False))
            return self.setTypingStyleProperty(property_name, new_value)

        start, finish = selected_range
        new_value = not self.selectionAllHasStyleProperty(
            start,
            finish,
            property_name,
            True,
        )
        result = self.applyStylePropertyToRange(start, finish, property_name, new_value)
        self.updateToolbarStyleFromSelection()
        return result

    def toggleBoldForSelection(self):
        return self.toggleStylePropertyForSelection("bold")

    def toggleItalicForSelection(self):
        return self.toggleStylePropertyForSelection("italic")

    def toggleUnderlineForSelection(self):
        return self.toggleStylePropertyForSelection("underline")

    def applyCenterAlignmentFromMenu(self):
        alignment = "center" if self.center_menu_var.get() else "left"
        return self.toggleCenterAlignmentForSelection(alignment)

    def toggleCenterAlignmentForSelection(self, alignment=None):
        requested_alignment = (
            None
            if alignment is None
            else self.normalizeAlignment(alignment)
        )
        selected_range = self.selectedTextRange(show_error=False)
        if selected_range is None:
            current = self.text.index('insert')
            target_line_number = int(self.text.index(f'{current} linestart').split('.')[0])
            self.removeCenteredTextPadding()
            last_line = int(self.text.index('end-1c').split('.')[0])
            target_line_number = min(target_line_number, last_line)
            current = self.text.index(f'{target_line_number}.0')
            line_start = self.text.index(f'{current} linestart')
            line_end = self.text.index(f'{current} lineend')
            if self.text.compare(line_start, '==', line_end):
                new_alignment = requested_alignment
                if new_alignment is None:
                    new_alignment = (
                        "left"
                        if self.typing_style.get("alignment") == "center"
                        else "center"
                    )
                return self.setTypingStyleProperty("alignment", new_alignment)

            new_alignment = requested_alignment
            if new_alignment is None:
                new_alignment = (
                    "left"
                    if self.selectionAllHasStyleProperty(
                        line_start,
                        line_end,
                        "alignment",
                        "center",
                    )
                    else "center"
                )
            result = self.applyStylePropertyToRange(
                line_start,
                line_end,
                "alignment",
                new_alignment,
            )
            self.updateToolbarStyleFromSelection()
            self.scheduleCenteredTextLayoutRefresh()
            return result

        self.removeCenteredTextPadding()
        selected_range = self.selectedTextRange(show_error=False)
        if selected_range is None:
            return 'break'

        start, finish = selected_range
        line_ranges = self.selectionLineRanges(start, finish)
        history_start = line_ranges[0][0]
        history_finish = line_ranges[-1][1]
        modified_before = bool(self.text.edit_modified())
        before = self.captureStyleRuns(history_start, history_finish)
        new_alignment = requested_alignment
        if new_alignment is None:
            new_alignment = (
                "left"
                if self.lineRangesAllHaveStyleProperty(line_ranges, "alignment", "center")
                else "center"
            )
        result = 'break'
        for line_start, line_end in line_ranges:
            if self.text.compare(line_start, '<', line_end):
                result = self.applyStylePropertyToRange(
                    line_start,
                    line_end,
                    "alignment",
                    new_alignment,
                    record_history=False,
                )
        self.recordFormattingHistory(
            history_start,
            history_finish,
            before,
            modified_before,
        )
        self.updateToolbarStyleFromSelection()
        self.scheduleCenteredTextLayoutRefresh()
        return result

    def applySelectedFontFamily(self):
        return self.applyStylePropertyToSelection(
            "font_family",
            self.font_family_var.get() or self.DEFAULT_FONT_FAMILY,
        )

    def applySelectedFontSize(self):
        try:
            font_size = int(self.font_size_var.get())
        except (tk.TclError, ValueError):
            font_size = self.DEFAULT_FONT_SIZE

        font_size = min(96, max(6, font_size))
        self.font_size_var.set(font_size)
        return self.applyStylePropertyToSelection("font_size", font_size)

    def askForFontSize(self):
        font_size = simpledialog.askinteger(
            'Font Size',
            'Size:',
            parent=self.text.widget.winfo_toplevel(),
            initialvalue=self.font_size_var.get(),
            minvalue=6,
            maxvalue=96,
        )
        if font_size is None:
            return None

        self.font_size_var.set(font_size)
        return self.applySelectedFontSize()

    def chooseTextColorForSelection(self):
        return self.chooseStyleColor('color', 'Choose text color')

    def chooseHighlightColorForSelection(self):
        return self.chooseStyleColor('highlight', 'Choose highlight color', default='#ffff00')

    def clearHighlightForSelection(self):
        return self.applyStylePropertyToSelection('highlight', None)

    def chooseStyleColor(self, property_name, title, default=None):
        current_color = self.currentFormattingStyle().get(property_name) or default
        selected_color = colorchooser.askcolor(
            color=current_color,
            parent=self.text.widget.winfo_toplevel(),
            title=title,
        )
        if selected_color[1] is None:
            return None

        return self.applyStylePropertyToSelection(property_name, selected_color[1])

    def availableNodePaths(self):
        """Return every note path without depending on lazy tree expansion."""
        root = self._node_root_path()
        paths = []
        for directory, _subdirectories, filenames in os.walk(root):
            for filename in filenames:
                if not filename.lower().endswith('.rtf'):
                    continue
                full_path = os.path.join(directory, filename)
                relative_path = os.path.relpath(full_path, root)
                paths.append(os.path.splitext(relative_path)[0])
        return sorted(paths, key=str.casefold)

    def hyperlinkTagAt(self, index):
        return next(
            (
                tag
                for tag in self.text.tag_names(index)
                if tag in self.hyperlink_tags
            ),
            None,
        )

    def hyperlinkCoveringRange(self, start, finish):
        """Return one link tag only when it covers the complete selection."""
        for tag in self.text.tag_names(start):
            if tag not in self.hyperlink_tags:
                continue
            ranges = list(self.text.tag_ranges(tag))
            for range_start, range_finish in zip(ranges[0::2], ranges[1::2]):
                if (
                    self.text.compare(range_start, '<=', start)
                    and self.text.compare(range_finish, '>=', finish)
                ):
                    return tag
        return None

    def hyperlinkRangeAt(self, tag, index):
        """Return the contiguous range for a hyperlink tag at an index."""
        if tag not in self.hyperlink_tags:
            return None

        ranges = list(self.text.tag_ranges(tag))
        for range_start, range_finish in zip(ranges[0::2], ranges[1::2]):
            if (
                self.text.compare(index, '>=', range_start)
                and self.text.compare(index, '<', range_finish)
            ):
                return self.text.index(range_start), self.text.index(range_finish)
        return None

    def copyContextHyperlink(self):
        """Copy the destination of the most recently right-clicked link."""
        tag = getattr(self, 'context_hyperlink_tag', None)
        link = self.hyperlink_tags.get(tag)
        if link is None:
            return None

        self.window.clipboard_clear()
        self.window.clipboard_append(link['target'])
        return 'break'

    def editContextHyperlink(self):
        """Select and edit the most recently right-clicked hyperlink."""
        tag = getattr(self, 'context_hyperlink_tag', None)
        index = getattr(self, 'context_hyperlink_index', None)
        if tag is None or index is None:
            return None

        link_range = self.hyperlinkRangeAt(tag, index)
        if link_range is None:
            return None

        start, finish = link_range
        self.text.tag_remove('sel', '1.0', 'end')
        self.text.tag_add('sel', start, finish)
        self.text.mark_set('insert', start)
        self.text.see(start)
        return self.showInsertHyperlinkDialog()

    def removeHyperlinksFromRange(self, start, finish):
        for tag in list(self.hyperlink_tags):
            ranges = list(self.text.tag_ranges(tag))
            overlaps = any(
                self.text.compare(range_start, '<', finish)
                and self.text.compare(range_finish, '>', start)
                for range_start, range_finish in zip(
                    ranges[0::2],
                    ranges[1::2],
                )
            )
            if overlaps:
                self.text.tag_remove(tag, start, finish)
            if not self.text.tag_ranges(tag):
                self.hyperlink_tags.pop(tag, None)
                self.text.tag_delete(tag)

    def createHyperlinkTag(self, kind, target):
        tag = f'{self.HYPERLINK_TAG_PREFIX}{self.hyperlink_tag_counter}'
        self.hyperlink_tag_counter += 1
        link = {
            'kind': kind if kind in {'node', 'url', 'file'} else 'url',
            'target': target,
        }
        self.hyperlink_tags[tag] = link
        self.text.tag_configure(tag, foreground='#0563c1', underline=True)
        self.text.tag_bind(
            tag,
            '<Enter>',
            lambda _event: self.configureTextCursor(self.HYPERLINK_CURSOR),
        )
        self.text.tag_bind(
            tag,
            '<Leave>',
            lambda _event: self.configureTextCursor(self.TEXT_CURSOR),
        )
        self.text.tag_bind(
            tag,
            '<Button-1>',
            lambda _event, link_tag=tag: self.activateHyperlinkTag(link_tag),
        )
        return tag

    def applyHyperlinkToRange(self, start, finish, kind, target):
        kind = kind if kind in {'node', 'url', 'file'} else 'url'
        target = target.strip()
        if not target:
            return None
        if kind == 'node':
            target = os.path.normpath(target).replace(os.sep, '/')

        self.removeHyperlinksFromRange(start, finish)
        tag = self.createHyperlinkTag(kind, target)
        self.text.tag_add(tag, start, finish)
        self.markCurrentDocumentModified()
        return tag

    def activateHyperlinkTag(self, tag):
        link = self.hyperlink_tags.get(tag)
        if link is None:
            return 'break'
        return self.activateHyperlink(link['kind'], link['target'])

    def activateHyperlink(self, kind, target):
        if kind == 'node':
            relative_path = os.path.normpath(target.replace('/', os.sep))
            if self.active_document is not None and self.active_document.window is not None:
                self.openNoteInNewWindow(relative_path)
                return 'break'
            if self.selectNodePath(relative_path) is None:
                messagebox.showerror(
                    'Note not found',
                    f'The linked note no longer exists:\n{relative_path}',
                )
            return 'break'

        try:
            self.openWithDefaultApplication(target)
        except (AttributeError, OSError) as exc:
            messagebox.showerror(
                'Could not open hyperlink',
                f'{target}\n\n{exc}',
            )
        return 'break'

    def openWithDefaultApplication(self, target):
        """Open a URL or local path with the platform's registered application."""
        if os.name == 'nt':
            os.startfile(target)
        elif sys.platform == 'darwin':
            subprocess.Popen(['open', target])
        else:
            subprocess.Popen(['xdg-open', target])

    def showInsertHyperlinkDialog(self, event=None):
        selected_range = self.selectedTextRange(show_error=True)
        if selected_range is None:
            return 'break' if event is not None else None

        if self.UI_popup is not None:
            self.UI_popup.lift()
            return 'break' if event is not None else None

        start, finish = selected_range
        existing_tag = self.hyperlinkCoveringRange(start, finish)
        existing_link = self.hyperlink_tags.get(existing_tag, {})

        self.UI_popup = (link_win := tk.Toplevel(self.window))
        dialog_title = 'Edit Hyperlink' if existing_tag else 'Insert Hyperlink'
        link_win.title(dialog_title)
        link_win.geometry('520x235')
        link_win.resizable(True, False)
        link_win.transient(self.window)
        link_win.wm_protocol('WM_DELETE_WINDOW', self.killUIPopup)
        link_win.grid_columnconfigure(0, weight=1)

        kind_var = tk.StringVar(value=existing_link.get('kind', 'url'))
        target_var = tk.StringVar(value=existing_link.get('target', ''))
        node_paths = self.availableNodePaths()
        display_node_paths = [
            path.replace(os.sep, '/')
            for path in node_paths
        ]
        if kind_var.get() == 'node' and target_var.get():
            target_var.set(target_var.get().replace(os.sep, '/'))

        type_frame = ttk.LabelFrame(link_win, text='Link to', padding=8)
        type_frame.grid(row=0, column=0, sticky='ew', padx=12, pady=(12, 6))
        for column in range(3):
            type_frame.grid_columnconfigure(column, weight=1)
        ttk.Radiobutton(
            type_frame,
            text='Notebook node',
            variable=kind_var,
            value='node',
        ).grid(row=0, column=0, sticky='w')
        ttk.Radiobutton(
            type_frame,
            text='Website or other URL',
            variable=kind_var,
            value='url',
        ).grid(row=0, column=1, sticky='w')
        ttk.Radiobutton(
            type_frame,
            text='File URL',
            variable=kind_var,
            value='file',
        ).grid(row=0, column=2, sticky='w')

        target_frame = ttk.Frame(link_win, padding=(12, 6))
        target_frame.grid(row=1, column=0, sticky='ew')
        target_frame.grid_columnconfigure(1, weight=1)
        ttk.Label(target_frame, text='Destination:').grid(
            row=0,
            column=0,
            sticky='w',
            padx=(0, 8),
        )
        node_combo = ttk.Combobox(
            target_frame,
            values=display_node_paths,
            textvariable=target_var,
            state='readonly',
        )
        target_entry = ttk.Entry(target_frame, textvariable=target_var)
        browse_button = ttk.Button(target_frame, text='Browse...')

        hint_var = tk.StringVar()
        ttk.Label(
            link_win,
            textvariable=hint_var,
            foreground='#555555',
        ).grid(row=2, column=0, sticky='w', padx=14)

        def browse_for_file():
            filename = filedialog.askopenfilename(parent=link_win)
            if filename:
                target_var.set(Path(filename).resolve().as_uri())

        browse_button.configure(command=browse_for_file)

        def show_target_control(*_args):
            node_combo.grid_forget()
            target_entry.grid_forget()
            browse_button.grid_forget()
            if kind_var.get() == 'node':
                node_combo.grid(row=0, column=1, sticky='ew')
                hint_var.set('Choose a note in this notebook.')
                if target_var.get() not in display_node_paths:
                    target_var.set(display_node_paths[0] if display_node_paths else '')
            else:
                target_entry.grid(row=0, column=1, sticky='ew')
                if kind_var.get() == 'file':
                    browse_button.grid(row=0, column=2, padx=(8, 0))
                    hint_var.set('Use Browse, a file:// URL, or a path your computer can open.')
                else:
                    hint_var.set('Examples: https://example.com, mailto:name@example.com')
                target_entry.focus_set()

        kind_var.trace_add('write', show_target_control)
        show_target_control()

        button_frame = ttk.Frame(link_win, padding=12)
        button_frame.grid(row=3, column=0, sticky='e')

        def apply_link():
            target = target_var.get().strip()
            if not target:
                messagebox.showerror(
                    'Destination required',
                    'Choose or enter a hyperlink destination.',
                    parent=link_win,
                )
                return None
            self.applyHyperlinkToRange(
                start,
                finish,
                kind_var.get(),
                target,
            )
            self.killUIPopup()
            self.text.focus_set()
            return 'break'

        ttk.Button(button_frame, text='Cancel', command=self.killUIPopup).pack(
            side='right',
        )
        action_label = 'Save' if existing_tag else 'Insert'
        ttk.Button(button_frame, text=action_label, command=apply_link).pack(
            side='right',
            padx=(0, 8),
        )
        link_win.bind('<Return>', lambda _event: apply_link())
        link_win.bind('<Escape>', lambda _event: self.killUIPopup())
        return 'break' if event is not None else link_win

    def insertSpecialCharacter(self, character):
        """Insert one Unicode character using the active typing style."""
        if not character or self.text.widget.cget('state') == 'disabled':
            return None

        self.text.edit_separator()
        if self.text.tag_ranges('sel'):
            self.text.delete('sel.first', 'sel.last')
        self.insertStyledText('insert', character, self.typing_style)
        self.text.edit_separator()
        self.text.see('insert')
        self.text.focus_set()
        self.markCurrentDocumentModified()
        self.updateToolbarStyleFromSelection()
        self.rememberSpecialCharacter(character)
        return 'break'

    def recentSpecialCharacters(self):
        raw = self.config_dict.get('symbol_picker', 'recent', fallback='[]')
        try:
            entries = json.loads(raw)
        except ValueError:
            return []
        if not isinstance(entries, list):
            return []
        return list(dict.fromkeys(
            entry for entry in entries
            if isinstance(entry, str) and len(entry) == 1 and entry.isprintable() and not entry.isspace()
        ))[:RECENT_SYMBOL_LIMIT]

    def rememberSpecialCharacter(self, character):
        recent = [symbol for symbol in self.recentSpecialCharacters() if symbol != character]
        recent.insert(0, character)
        if not self.config_dict.has_section('symbol_picker'):
            self.config_dict.add_section('symbol_picker')
        self.config_dict.set('symbol_picker', 'recent', json.dumps(recent[:RECENT_SYMBOL_LIMIT]))
        try:
            self.writeConfig()
        except OSError as exc:
            self.LogWithDateTime('Could not save recent symbols:', exc)

    def showInsertSpecialCharacterDialog(self, event=None):
        """Show a categorized character palette for insertion into the note."""
        if self.UI_popup is not None:
            self.UI_popup.lift()
            return 'break' if event is not None else None

        self.cancelPendingNodePreview()
        owner = self.text.widget.winfo_toplevel()
        self.UI_popup = (special_win := tk.Toplevel(owner))
        special_win.withdraw()
        special_win.title('Insert Special Character')
        special_win.geometry('650x500')
        special_win.minsize(480, 380)
        special_win.transient(owner)
        special_win.wm_protocol('WM_DELETE_WINDOW', self.killUIPopup)
        special_win.grid_rowconfigure(0, weight=1)
        special_win.grid_columnconfigure(0, weight=1)

        content = ttk.Frame(special_win, padding=12)
        content.grid(row=0, column=0, sticky='nsew')
        content.grid_rowconfigure(2, weight=1)
        content.grid_columnconfigure(0, weight=1)

        category_names = [name for name, _characters in SPECIAL_CHARACTER_GROUPS]
        characters_by_category = dict(SPECIAL_CHARACTER_GROUPS)
        category_var = tk.StringVar(value=category_names[0])

        category_row = ttk.Frame(content)
        category_row.grid(row=0, column=0, sticky='ew', pady=(0, 8))
        category_row.grid_columnconfigure(1, weight=1)
        ttk.Label(category_row, text='Category:').grid(
            row=0,
            column=0,
            sticky='w',
            padx=(0, 8),
        )
        category_combo = ttk.Combobox(
            category_row,
            textvariable=category_var,
            values=category_names,
            state='readonly',
            exportselection=False,
        )
        category_combo.grid(row=0, column=1, sticky='ew')

        palette = ttk.Frame(content)
        palette.grid(row=2, column=0, sticky='nsew')
        palette.grid_rowconfigure(0, weight=1)
        palette.grid_columnconfigure(0, weight=1)
        character_canvas = tk.Canvas(
            palette,
            borderwidth=0,
            highlightthickness=0,
            height=280,
        )
        character_canvas.grid(row=0, column=0, sticky='nsew')
        character_scrollbar = ttk.Scrollbar(
            palette,
            orient='vertical',
            command=character_canvas.yview,
        )
        character_scrollbar.grid(row=0, column=1, sticky='ns')
        character_canvas.configure(yscrollcommand=character_scrollbar.set)

        character_frame = ttk.Frame(character_canvas, padding=2)
        palette_window = character_canvas.create_window(
            (0, 0),
            window=character_frame,
            anchor='nw',
        )
        character_frame.bind(
            '<Configure>',
            lambda _event: character_canvas.configure(
                scrollregion=character_canvas.bbox('all'),
            ),
        )
        character_canvas.bind(
            '<Configure>',
            lambda event: character_canvas.itemconfigure(
                palette_window,
                width=event.width,
            ),
        )

        selected_character = tk.StringVar(value='')
        character_detail = tk.StringVar(value='Select a character to see its name.')
        detail_row = ttk.Frame(content, padding=(0, 10, 0, 4))
        detail_row.grid(row=3, column=0, sticky='ew')
        detail_row.grid_columnconfigure(1, weight=1)
        ttk.Label(
            detail_row,
            textvariable=selected_character,
            font=(self.DEFAULT_FONT_FAMILY, 24),
            width=2,
            anchor='center',
        ).grid(row=0, column=0, rowspan=2, sticky='w', padx=(2, 10))
        ttk.Label(
            detail_row,
            textvariable=character_detail,
        ).grid(row=0, column=1, sticky='w')
        ttk.Label(
            detail_row,
            text='Double-click a character to insert it immediately.',
            foreground='#555555',
        ).grid(row=1, column=1, sticky='w')

        character_buttons = []
        selected_button = None

        def select_character(character, button):
            nonlocal selected_button
            selected_character.set(character)
            code_point = f'U+{ord(character):04X}'
            character_detail.set(
                f'{code_point}  {unicodedata.name(character, "Unnamed character")}'
            )
            if selected_button is not None:
                selected_button.configure(relief='raised')
            button.configure(relief='sunken')
            selected_button = button

        def insert_selected():
            character = selected_character.get()
            if not character:
                return None
            self.insertSpecialCharacter(character)
            self.killUIPopup()
            self.text.focus_set()
            return 'break'

        def insert_from_double_click(character, button):
            select_character(character, button)
            return insert_selected()

        def character_grid(parent, characters, width):
            columns = 12
            for column in range(columns):
                parent.grid_columnconfigure(column, weight=1, uniform='character')
            buttons = []
            for position, character in enumerate(characters):
                button = tk.Button(
                    parent,
                    text=character,
                    width=width,
                    height=1,
                    font=(self.DEFAULT_FONT_FAMILY, 16),
                )
                button.configure(
                    command=lambda value=character, own_button=button: select_character(
                        value,
                        own_button,
                    ),
                )
                button.bind(
                    '<Double-ButtonRelease-1>',
                    lambda _double_event, value=character, own_button=button:
                        insert_from_double_click(value, own_button),
                )
                button.grid(
                    row=position // columns,
                    column=position % columns,
                    sticky='nsew',
                    padx=2,
                    pady=2,
                )
                buttons.append(button)
            return buttons

        def rebuild_palette(_event=None):
            nonlocal selected_button
            if selected_button is not None:
                selected_button.configure(relief='raised')
                selected_button = None
            for button in character_buttons:
                button.destroy()

            characters = characters_by_category[category_var.get()]
            character_buttons[:] = character_grid(character_frame, characters, width=3)

            character_canvas.yview_moveto(0)
            select_character(characters[0], character_buttons[0])

        category_combo.bind('<<ComboboxSelected>>', rebuild_palette)

        recent = self.recentSpecialCharacters()
        if recent:
            recent_frame = ttk.Frame(content, name='recent_symbols')
            recent_frame.grid(row=1, column=0, sticky='ew', pady=(0, 8))
            ttk.Label(recent_frame, text='Recent symbols').pack(anchor='w', pady=(0, 2))
            recent_grid = ttk.Frame(recent_frame)
            recent_grid.pack(fill='x')
            character_grid(recent_grid, recent, width=2)

        button_row = ttk.Frame(content)
        button_row.grid(row=4, column=0, sticky='e', pady=(8, 0))
        ttk.Button(
            button_row,
            text='Cancel',
            command=self.killUIPopup,
        ).pack(side='right')
        ttk.Button(
            button_row,
            text='Insert',
            command=insert_selected,
        ).pack(side='right', padx=(0, 8))

        def grab_picker(map_event):
            if map_event.widget is special_win:
                special_win.grab_set()
                category_combo.focus_set()

        special_win.bind('<Map>', grab_picker)
        def clear_picker(destroy_event):
            if destroy_event.widget is special_win and self.UI_popup is special_win:
                self.UI_popup = None

        special_win.bind('<Destroy>', clear_picker)
        special_win.bind('<Escape>', lambda _event: self.killUIPopup() or 'break')
        special_win.bind('<Return>', lambda _event: insert_selected())
        rebuild_palette()
        special_win.deiconify()
        return 'break' if event is not None else special_win

    def showInsertTableDialog(self):
        if self.UI_popup is not None:
            self.UI_popup.lift()
            return None

        self.UI_popup = (tableWin := tk.Toplevel(self.window))
        tableWin.title('Insert Table')
        tableWin.geometry('260x165')
        tableWin.resizable(False, False)
        tableWin.wm_protocol('WM_DELETE_WINDOW', self.killUIPopup)

        rows_var = tk.IntVar(value=3)
        columns_var = tk.IntVar(value=3)
        header_var = tk.BooleanVar(value=True)

        tk.Label(tableWin, text='Rows').grid(row=0, column=0, sticky='e', padx=(14, 8), pady=(14, 6))
        rows_spin = tk.Spinbox(tableWin, from_=1, to=50, width=6, textvariable=rows_var)
        rows_spin.grid(row=0, column=1, sticky='w', pady=(14, 6))

        tk.Label(tableWin, text='Columns').grid(row=1, column=0, sticky='e', padx=(14, 8), pady=6)
        columns_spin = tk.Spinbox(tableWin, from_=1, to=20, width=6, textvariable=columns_var)
        columns_spin.grid(row=1, column=1, sticky='w', pady=6)

        header_check = tk.Checkbutton(tableWin, text='Header row', variable=header_var)
        header_check.grid(row=2, column=0, columnspan=2, sticky='w', padx=14, pady=6)

        buttonFrame = tk.Frame(tableWin)
        buttonFrame.grid(row=3, column=0, columnspan=2, sticky='e', padx=14, pady=(8, 12))

        def applyTable():
            try:
                rows = int(rows_var.get())
                columns = int(columns_var.get())
            except (tk.TclError, ValueError):
                messagebox.showerror('Invalid table size', 'Rows and columns must be numbers')
                return None

            self.insertTable(rows, columns, header_var.get())
            self.killUIPopup()
            return None

        tk.Button(buttonFrame, text='Insert', command=applyTable).pack(side='right')
        tk.Button(buttonFrame, text='Cancel', command=self.killUIPopup).pack(side='right', padx=(0, 6))

        rows_spin.bind('<Return>', lambda _: applyTable())
        columns_spin.bind('<Return>', lambda _: applyTable())
        rows_spin.focus_set()
        rows_spin.selection_range(0, len(rows_spin.get()))

        return None

    def columnLabel(self, column_index):
        label = ''
        column_index += 1
        while column_index:
            column_index, remainder = divmod(column_index - 1, 26)
            label = chr(ord('A') + remainder) + label
        return label

    def formatTableRow(self, cells):
        return '| ' + '\t| '.join(cells) + '\t|'

    def buildTableText(self, rows, columns, has_header=False):
        rows = min(50, max(1, int(rows)))
        columns = min(20, max(1, int(columns)))
        table_rows = []

        if has_header:
            header_cells = [
                f'Col {self.columnLabel(column_index)}'
                for column_index in range(columns)
            ]
            separator_cells = [
                '-' * max(3, len(cell))
                for cell in header_cells
            ]
            table_rows.append(self.formatTableRow(header_cells))
            table_rows.append(self.formatTableRow(separator_cells))
            rows -= 1

        cell_number = 1
        for _ in range(rows):
            cells = []
            for _ in range(columns):
                cells.append(f'Cell {cell_number}')
                cell_number += 1
            table_rows.append(self.formatTableRow(cells))

        return '\n'.join(table_rows)

    def insertTable(self, rows, columns, has_header=False):
        rows = min(50, max(1, int(rows)))
        columns = min(20, max(1, int(columns)))

        if self.text.tag_ranges('sel'):
            self.text.delete('sel.first', 'sel.last')

        self.insertStyledText('insert', self.buildTableText(rows, columns, has_header), self.typing_style)
        self.refreshTableLayout()
        self.text.see('insert')
        self.updateToolbarStyleFromSelection()
        return 'break'

    def isTableTag(self, tag):
        return tag.startswith(self.TABLE_TAG_PREFIX)

    def removeTableLayoutTags(self):
        for tag in list(self.text.tag_names()):
            if self.isTableTag(tag):
                self.text.tag_delete(tag)

    def lineHasTableCells(self, line_number):
        return '\t' in self.text.get(f'{line_number}.0', f'{line_number}.end')

    def tableCellPartsFromText(self, line):
        """Return cell text and source spans from tab- or pipe-delimited text."""
        if '\t' in line:
            segment_starts = [0]
            segment_finishes = []
            for position, character in enumerate(line):
                if character == '\t':
                    segment_finishes.append(position)
                    segment_starts.append(position + 1)
            segment_finishes.append(len(line))
            segments = list(zip(segment_starts, segment_finishes))
            if (
                segments
                and line[segments[-1][0]:segments[-1][1]].strip() in ('', '|')
            ):
                segments.pop()
        elif '|' in line:
            pipe_positions = [
                position
                for position, character in enumerate(line)
                if character == '|'
            ]
            boundaries = [-1, *pipe_positions, len(line)]
            segments = [
                (boundaries[index] + 1, boundaries[index + 1])
                for index in range(len(boundaries) - 1)
            ]
            if segments and not line[segments[0][0]:segments[0][1]].strip():
                segments.pop(0)
            if segments and not line[segments[-1][0]:segments[-1][1]].strip():
                segments.pop()
        else:
            return [], []

        cells = []
        spans = []
        for start, finish in segments:
            while start < finish and line[start].isspace():
                start += 1
            while finish > start and line[finish - 1].isspace():
                finish -= 1
            if start < finish and line[start] == '|':
                start += 1
                while start < finish and line[start].isspace():
                    start += 1
            if finish > start and line[finish - 1] == '|':
                finish -= 1
                while finish > start and line[finish - 1].isspace():
                    finish -= 1
            cells.append(line[start:finish])
            spans.append((start, finish))
        return cells, spans

    def tableCellsFromText(self, line):
        """Parse the app's tab rows and conventional pipe-delimited rows."""
        cells, _spans = self.tableCellPartsFromText(line)
        return cells

    def tableCellSpansFromText(self, line):
        """Return source character spans for the parsed cell contents."""
        _cells, spans = self.tableCellPartsFromText(line)
        return spans

    def tableRowCells(self, line_number):
        line = self.text.get(f'{line_number}.0', f'{line_number}.end')
        return self.tableCellsFromText(line)

    def lineHasRepairableTableCells(self, line_number):
        line = self.text.get(f'{line_number}.0', f'{line_number}.end')
        cells = self.tableCellsFromText(line)
        return (
            len(cells) >= 2
            or (
                len(cells) == 1
                and line.strip().startswith('|')
                and line.strip().endswith('|')
            )
        )

    def isTableSeparatorCells(self, cells):
        return bool(cells) and all(re.fullmatch(r'-+', cell or '') for cell in cells)

    def tableRangeAtIndex(self, index):
        """Return the contiguous table line range containing a text index."""
        line_number = int(self.text.index(index).split('.')[0])
        if not self.lineHasTableCells(line_number):
            return None

        start_line = line_number
        while start_line > 1 and self.lineHasTableCells(start_line - 1):
            start_line -= 1

        finish_line = line_number
        last_line = int(self.text.index('end-1c').split('.')[0])
        while finish_line < last_line and self.lineHasTableCells(finish_line + 1):
            finish_line += 1

        return start_line, finish_line

    def repairableTableRangeAtIndex(self, index):
        """Return adjacent rows that can be normalized into a table."""
        line_number = int(self.text.index(index).split('.')[0])
        if not self.lineHasRepairableTableCells(line_number):
            return None

        start_line = line_number
        while (
            start_line > 1
            and self.lineHasRepairableTableCells(start_line - 1)
        ):
            start_line -= 1

        finish_line = line_number
        last_line = int(self.text.index('end-1c').split('.')[0])
        while (
            finish_line < last_line
            and self.lineHasRepairableTableCells(finish_line + 1)
        ):
            finish_line += 1

        return start_line, finish_line

    def tableColumnAtIndex(self, index):
        """Return the zero-based table column under a text index."""
        resolved_index = self.text.index(index)
        line_number, character = (
            int(value)
            for value in resolved_index.split('.')
        )
        line = self.text.get(f'{line_number}.0', f'{line_number}.end')
        cells = self.tableCellsFromText(line)
        if not cells:
            return 0

        prefix = line[:character]
        if '\t' in line:
            column = prefix.count('\t')
        else:
            column = prefix.count('|')
            if line.lstrip().startswith('|'):
                column -= 1
        return min(len(cells) - 1, max(0, column))

    def tableRowsForExport(self, table_range):
        """Return table rows and whether the first row is a header."""
        start_line, finish_line = table_range
        rows = [
            self.tableRowCells(line_number)
            for line_number in range(start_line, finish_line + 1)
        ]
        has_header = len(rows) > 1 and self.isTableSeparatorCells(rows[1])
        if has_header:
            del rows[1]
        return rows, has_header

    def currentTableRangeForCopy(self):
        table_range = getattr(self, 'context_table_range', None)
        if table_range is not None:
            start_line, finish_line = table_range
            if all(
                self.lineHasRepairableTableCells(line_number)
                for line_number in range(start_line, finish_line + 1)
            ):
                return table_range
        return (
            self.repairableTableRangeAtIndex('insert')
            or self.tableRangeAtIndex('insert')
        )

    def normalizedTableRows(self, table_range, insert_column=None):
        """Return equally sized rows ready for the app's normal table syntax."""
        start_line, finish_line = table_range
        rows = [
            self.tableRowCells(line_number)
            for line_number in range(start_line, finish_line + 1)
        ]
        column_count = max((len(cells) for cells in rows), default=1)
        has_header = len(rows) > 1 and self.isTableSeparatorCells(rows[1])
        rows = [
            cells + [''] * (column_count - len(cells))
            for cells in rows
        ]

        if insert_column is not None:
            insert_column = min(column_count, max(0, insert_column))
            for row_number, cells in enumerate(rows):
                value = '---' if has_header and row_number == 1 else ''
                cells.insert(insert_column, value)
            column_count += 1

        if has_header:
            widths = [3] * column_count
            for row_number, cells in enumerate(rows):
                if row_number == 1:
                    continue
                for column_number, cell in enumerate(cells):
                    widths[column_number] = max(
                        widths[column_number],
                        len(cell),
                    )
            rows[1] = ['-' * width for width in widths]

        return rows

    def formattedTableRowWithCellSpans(self, cells):
        """Format a row and report where each cell's content was placed."""
        pieces = ['| ']
        spans = []
        position = 2
        for column_number, cell in enumerate(cells):
            start = position
            pieces.append(cell)
            position += len(cell)
            spans.append((start, position))
            pieces.append('\t|')
            position += 2
            if column_number < len(cells) - 1:
                pieces.append(' ')
                position += 1
        return ''.join(pieces), spans

    def tableCellTagRuns(self, line_number, spans):
        """Capture rich-text tags relative to each cell's content."""
        cell_runs = []
        for start, finish in spans:
            runs = []
            active_tags = None
            run_start = 0
            for position in range(start, finish):
                tags = tuple(
                    tag
                    for tag in self.text.tag_names(
                        f'{line_number}.{position}'
                    )
                    if (
                        tag != 'sel'
                        and not self.isTableTag(tag)
                        and not self.isAlignmentPaddingTag(tag)
                    )
                )
                if active_tags is None:
                    active_tags = tags
                    run_start = position - start
                elif tags != active_tags:
                    if active_tags:
                        runs.append((
                            run_start,
                            position - start,
                            active_tags,
                        ))
                    active_tags = tags
                    run_start = position - start
            if active_tags:
                runs.append((run_start, finish - start, active_tags))
            cell_runs.append(runs)
        return cell_runs

    def replaceTableRange(
        self,
        table_range,
        rows,
        row_sources=None,
        column_sources=None,
    ):
        """Replace a table block as one undoable edit and refresh its layout."""
        start_line, finish_line = table_range
        source_tag_runs = []
        for line_number in range(start_line, finish_line + 1):
            line = self.text.get(f'{line_number}.0', f'{line_number}.end')
            source_tag_runs.append(
                self.tableCellTagRuns(
                    line_number,
                    self.tableCellSpansFromText(line),
                )
            )

        formatted_rows = [
            self.formattedTableRowWithCellSpans(cells)
            for cells in rows
        ]
        replacement = '\n'.join(row_text for row_text, _spans in formatted_rows)
        self.text.edit_separator()
        self.text.delete(f'{start_line}.0', f'{finish_line}.end')
        self.text.insert(f'{start_line}.0', replacement)

        if row_sources is None:
            row_sources = list(range(len(rows)))
        if column_sources is None:
            column_sources = list(range(max((len(row) for row in rows), default=0)))
        for row_number, source_row in enumerate(row_sources):
            if source_row is None or source_row >= len(source_tag_runs):
                continue
            target_line = start_line + row_number
            target_spans = formatted_rows[row_number][1]
            for column_number, source_column in enumerate(column_sources):
                if (
                    source_column is None
                    or source_column >= len(source_tag_runs[source_row])
                    or column_number >= len(target_spans)
                ):
                    continue
                target_start, target_finish = target_spans[column_number]
                target_length = target_finish - target_start
                for run_start, run_finish, tags in (
                    source_tag_runs[source_row][source_column]
                ):
                    run_finish = min(run_finish, target_length)
                    if run_finish <= run_start:
                        continue
                    for tag in tags:
                        self.text.tag_add(
                            tag,
                            f'{target_line}.{target_start + run_start}',
                            f'{target_line}.{target_start + run_finish}',
                        )
        self.text.edit_separator()
        self.context_table_range = (
            start_line,
            start_line + len(rows) - 1,
        )
        self.refreshTableLayout()
        self.markCurrentDocumentModified()
        self.text.focus_set()
        return self.context_table_range

    def boldTableHeaderCells(self, table_range):
        """Bold cell contents when a table has a header separator row."""
        start_line, finish_line = table_range
        if (
            finish_line <= start_line
            or not self.isTableSeparatorCells(
                self.tableRowCells(start_line + 1)
            )
        ):
            return None

        header_line = self.text.get(
            f'{start_line}.0',
            f'{start_line}.end',
        )
        for start, finish in self.tableCellSpansFromText(header_line):
            if start == finish:
                continue
            self.applyStylePropertyToRange(
                f'{start_line}.{start}',
                f'{start_line}.{finish}',
                'bold',
                True,
                record_history=False,
            )
        return None

    def reformatTable(self, event=None):
        """Restore missing delimiters and align every row to one column count."""
        table_range = self.currentTableRangeForCopy()
        if table_range is None:
            return None

        rows = self.normalizedTableRows(table_range)
        updated_range = self.replaceTableRange(table_range, rows)
        self.boldTableHeaderCells(updated_range)
        self.refreshTableLayout()
        target_line = min(
            getattr(self, 'context_table_line', table_range[0]),
            updated_range[1],
        )
        self.text.mark_set('insert', f'{target_line}.0')
        self.text.see('insert')
        return 'break'

    def addTableRowBelow(self, event=None):
        """Insert an empty row below the row targeted by the context menu."""
        table_range = self.currentTableRangeForCopy()
        if table_range is None:
            return None

        start_line, finish_line = table_range
        target_line = getattr(
            self,
            'context_table_line',
            int(self.text.index('insert').split('.')[0]),
        )
        target_line = min(finish_line, max(start_line, target_line))
        rows = self.normalizedTableRows(table_range)
        row_offset = target_line - start_line + 1
        if len(rows) > 1 and self.isTableSeparatorCells(rows[1]):
            row_offset = max(2, row_offset)
        rows.insert(row_offset, [''] * len(rows[0]))
        row_sources: list[int | None] = list(
            range(finish_line - start_line + 1)
        )
        row_sources.insert(row_offset, None)
        self.replaceTableRange(
            table_range,
            rows,
            row_sources=row_sources,
        )
        inserted_line = start_line + row_offset
        self.context_table_line = inserted_line
        self.text.mark_set('insert', f'{inserted_line}.2')
        self.text.see('insert')
        return 'break'

    def addTableColumnRight(self, event=None):
        """Insert an empty column to the right of the targeted table cell."""
        table_range = self.currentTableRangeForCopy()
        if table_range is None:
            return None

        target_column = getattr(
            self,
            'context_table_column',
            self.tableColumnAtIndex('insert'),
        )
        old_column_count = max(
            (
                len(self.tableRowCells(line_number))
                for line_number in range(table_range[0], table_range[1] + 1)
            ),
            default=1,
        )
        insert_column = min(
            old_column_count,
            max(0, target_column + 1),
        )
        rows = self.normalizedTableRows(
            table_range,
            insert_column=insert_column,
        )
        column_sources: list[int | None] = list(range(old_column_count))
        column_sources.insert(insert_column, None)
        updated_range = self.replaceTableRange(
            table_range,
            rows,
            column_sources=column_sources,
        )
        self.context_table_column = insert_column
        target_line = min(
            getattr(self, 'context_table_line', table_range[0]),
            updated_range[1],
        )
        self.text.mark_set('insert', f'{target_line}.0')
        self.text.see('insert')
        return 'break'

    def tableAsTSV(self, table_range):
        rows, _has_header = self.tableRowsForExport(table_range)
        return '\n'.join('\t'.join(cells) for cells in rows)

    def tableAsHTML(self, table_range):
        rows, has_header = self.tableRowsForExport(table_range)
        lines = ['<table>']
        body_rows = rows

        if has_header and rows:
            lines.extend(['  <thead>', '    <tr>'])
            lines.extend(
                f'      <th>{html.escape(cell)}</th>'
                for cell in rows[0]
            )
            lines.extend(['    </tr>', '  </thead>'])
            body_rows = rows[1:]

        if body_rows:
            lines.append('  <tbody>')
            for cells in body_rows:
                lines.append('    <tr>')
                lines.extend(
                    f'      <td>{html.escape(cell)}</td>'
                    for cell in cells
                )
                lines.append('    </tr>')
            lines.append('  </tbody>')

        lines.append('</table>')
        return '\n'.join(lines)

    def clipboardHTMLPayload(self, fragment):
        """Build a byte-offset-correct Windows CF_HTML clipboard payload."""
        prefix = '<html><body><!--StartFragment-->'
        suffix = '<!--EndFragment--></body></html>'
        document = prefix + fragment + suffix
        header_template = (
            'Version:0.9\r\n'
            'StartHTML:{start_html:010d}\r\n'
            'EndHTML:{end_html:010d}\r\n'
            'StartFragment:{start_fragment:010d}\r\n'
            'EndFragment:{end_fragment:010d}\r\n'
        )
        placeholder_header = header_template.format(
            start_html=0,
            end_html=0,
            start_fragment=0,
            end_fragment=0,
        )
        start_html = len(placeholder_header.encode('utf-8'))
        start_fragment = start_html + len(prefix.encode('utf-8'))
        end_fragment = start_fragment + len(fragment.encode('utf-8'))
        end_html = start_html + len(document.encode('utf-8'))
        header = header_template.format(
            start_html=start_html,
            end_html=end_html,
            start_fragment=start_fragment,
            end_fragment=end_fragment,
        )
        return (header + document).encode('utf-8')

    def clipboardHyperlinkTarget(self, link):
        """Return a destination that other applications can open."""
        kind = link.get('kind', 'url')
        target = link.get('target', '')
        if kind == 'node':
            note_path = os.path.join(
                self._node_root_path(),
                target.replace('/', os.sep) + '.rtf',
            )
            return Path(note_path).resolve().as_uri()
        if kind == 'file' and not re.match(
            r'^[A-Za-z][A-Za-z0-9+.-]*://',
            target,
        ):
            return Path(target).resolve().as_uri()
        return target

    def selectionAsHTML(self, dumped_text, start):
        """Convert a text-widget selection to link-aware clipboard HTML."""
        active_padding_tags = []
        active_hyperlink_tags = [
            tag for tag in self.text.tag_names(start)
            if tag in self.hyperlink_tags
        ]
        parts = ['<span style="white-space: pre-wrap;">']

        def open_link(tag):
            target = self.clipboardHyperlinkTarget(self.hyperlink_tags[tag])
            parts.append(f'<a href="{html.escape(target, quote=True)}">')

        for tag in active_hyperlink_tags:
            open_link(tag)

        for token_type, token_value, _ in dumped_text:
            if token_type == 'tagon' and self.isAlignmentPaddingTag(token_value):
                active_padding_tags.append(token_value)
                continue

            if token_type == 'tagoff' and token_value in active_padding_tags:
                active_padding_tags.remove(token_value)
                continue

            if token_type == 'tagon' and token_value in self.hyperlink_tags:
                if token_value not in active_hyperlink_tags:
                    parts.extend('</a>' for _ in active_hyperlink_tags)
                    active_hyperlink_tags.clear()
                    open_link(token_value)
                    active_hyperlink_tags.append(token_value)
                continue

            if token_type == 'tagoff' and token_value in active_hyperlink_tags:
                active_hyperlink_tags.remove(token_value)
                parts.append('</a>')
                continue

            if token_type == 'text' and not active_padding_tags:
                parts.append(html.escape(token_value))

        parts.extend('</a>' for _ in active_hyperlink_tags)
        parts.append('</span>')
        return ''.join(parts)

    def copyTableAsTSV(self, event=None):
        table_range = self.currentTableRangeForCopy()
        if table_range is None:
            return None

        self.clip.open_clipboard()
        try:
            self.clip.clear_clipboard()
            self.setClipboardPlainText(self.tableAsTSV(table_range))
        finally:
            self.clip.close_clipboard()
        return 'break'

    def copyTableAsHTML(self, event=None):
        table_range = self.currentTableRangeForCopy()
        if table_range is None:
            return None

        fragment = self.tableAsHTML(table_range)
        self.clip.open_clipboard()
        try:
            self.clip.clear_clipboard()
            self.setClipboardPlainText(fragment)
            html_format = self.clip.register_format('HTML Format')
            if html_format is not None:
                self.clip.set_clipboard(
                    self.clipboardHTMLPayload(fragment),
                    html_format,
                )
        finally:
            self.clip.close_clipboard()
        return 'break'

    def resizeHeaderSeparatorForTable(self, start_line, finish_line):
        if finish_line - start_line < 1:
            return None

        separator_line = start_line + 1
        separator_cells = self.tableRowCells(separator_line)
        if not self.isTableSeparatorCells(separator_cells):
            return None
        if self.text.dump(f'{separator_line}.0', f'{separator_line}.end', window=True, image=True):
            return None

        column_count = len(separator_cells)
        column_widths = [3] * column_count
        for line_number in range(start_line, finish_line + 1):
            if line_number == separator_line:
                continue

            cells = self.tableRowCells(line_number)
            for column_index in range(min(column_count, len(cells))):
                column_widths[column_index] = max(
                    column_widths[column_index],
                    len(cells[column_index]),
                )

        resized_separator = self.formatTableRow([
            '-' * width
            for width in column_widths
        ])
        current_separator = self.text.get(f'{separator_line}.0', f'{separator_line}.end')
        if resized_separator == current_separator:
            return None

        self.text.delete(f'{separator_line}.0', f'{separator_line}.end')
        self.text.insert(f'{separator_line}.0', resized_separator)
        return None

    def tableLineCellWidths(self, line_number):
        line_start = f'{line_number}.0'
        line_end = f'{line_number}.end'
        widths = [0]
        font_cache = {}
        active_tags = list(self.text.tag_names(line_start))

        for token_type, token_value, _index in self.text.dump(
            line_start,
            line_end,
            tag=True,
            text=True,
            window=True,
        ):
            if token_type == 'tagon':
                if token_value not in active_tags:
                    active_tags.append(token_value)
                continue
            if token_type == 'tagoff':
                if token_value in active_tags:
                    active_tags.remove(token_value)
                continue
            if token_type == 'window' and token_value in self.embedded_files:
                # The requested size works for attachments outside the viewport too.
                widths[-1] += self.embedded_files[token_value]['widget'].winfo_reqwidth()
                continue
            if token_type != 'text':
                continue
            if any(self.isAlignmentPaddingTag(tag) for tag in active_tags):
                continue

            style = self.defaultTextStyle()
            for tag in active_tags:
                if tag in self.style_tags:
                    style.update(self.style_tags[tag])
            key = self._style_key(style)
            if key not in font_cache:
                font_cache[key] = self.textStyleFont(style)

            parts = token_value.split('\t')
            for part_number, part in enumerate(parts):
                widths[-1] += font_cache[key].measure(part)
                if part_number < len(parts) - 1:
                    widths.append(0)

        return widths

    def tableTabStopsForLines(self, start_line, finish_line):
        column_widths = []
        for line_number in range(start_line, finish_line + 1):
            cell_widths = self.tableLineCellWidths(line_number)
            for column_index, cell_width in enumerate(cell_widths):
                if column_index == len(column_widths):
                    column_widths.append(0)
                column_widths[column_index] = max(column_widths[column_index], cell_width)

        stops = []
        position = 0
        for width in column_widths[:-1]:
            position += max(width, self.TABLE_MIN_CELL_WIDTH) + self.TABLE_COLUMN_GAP
            stops.append(position)

        return tuple(stops)

    def refreshTableLayout(self):
        self.cancelScheduledTableLayoutRefresh()
        was_modified = bool(self.text.edit_modified())
        self.removeTableLayoutTags()

        last_line = int(self.text.index('end-1c').split('.')[0])
        line_number = 1
        blocks_by_tab_stops = {}
        while line_number <= last_line:
            if not self.lineHasTableCells(line_number):
                line_number += 1
                continue

            block_start = line_number
            while line_number <= last_line and self.lineHasTableCells(line_number):
                line_number += 1
            block_finish = line_number - 1

            self.resizeHeaderSeparatorForTable(block_start, block_finish)
            tab_stops = self.tableTabStopsForLines(block_start, block_finish)
            blocks_by_tab_stops.setdefault(tab_stops, []).append(
                (block_start, block_finish)
            )

        for layout_number, (tab_stops, blocks) in enumerate(
            blocks_by_tab_stops.items()
        ):
            tag = f'{self.TABLE_TAG_PREFIX}{layout_number}'
            self.text.tag_configure(tag, tabs=tab_stops)
            for block_start, block_finish in blocks:
                self.text.tag_add(
                    tag,
                    f'{block_start}.0',
                    f'{block_finish}.end',
                )

        self.text.edit_modified(was_modified)
        return None

    def scheduleTableLayoutRefresh(self, event=None):
        if self.table_layout_after_id is None:
            self.table_layout_after_id = self.window.after_idle(
                self.runScheduledTableLayoutRefresh
            )
        return None

    def cancelScheduledTableLayoutRefresh(self, event=None):
        if self.table_layout_after_id is not None:
            try:
                self.window.after_cancel(self.table_layout_after_id)
            except tk.TclError:
                pass
            self.table_layout_after_id = None

        return None

    def runScheduledTableLayoutRefresh(self):
        self.table_layout_after_id = None
        return self.refreshTableLayout()
        
    def flattenRTFTokens(self, structure):
        for token in structure:
            if isinstance(token, list):
                yield from self.flattenRTFTokens(token)
            else:
                yield token

    def firstRTFCommand(self, structure):
        for token in structure:
            if isinstance(token, tuple) and token[0] == 'RTFCMD':
                return token[1]
        return None

    def hasDirectRTFCommand(self, structure, command):
        """Check a group itself, without matching commands in child groups."""
        return any(
            isinstance(token, tuple)
            and token == ('RTFCMD', command)
            for token in structure
        )

    def findRTFGroup(self, structure, command):
        for token in structure:
            if isinstance(token, list):
                if self.firstRTFCommand(token) == command:
                    return token
                found = self.findRTFGroup(token, command)
                if found is not None:
                    return found
        return None

    def findRTFGroupWithDirectCommand(self, structure, command):
        r"""Find a group even when ``\*`` precedes its destination command."""
        for token in structure:
            if not isinstance(token, list):
                continue
            if self.hasDirectRTFCommand(token, command):
                return token
            found = self.findRTFGroupWithDirectCommand(token, command)
            if found is not None:
                return found
        return None

    def parseRTFFontTable(self, structure):
        font_group = self.findRTFGroup(structure, 'fonttbl')
        if font_group is None:
            return {0: self.DEFAULT_FONT_FAMILY}

        fonts = {}
        current_font_id = None
        font_name = ''

        for token_type, token_value in self.flattenRTFTokens(font_group):
            if token_type == 'RTFCMD':
                match = re.fullmatch(r'f(\d+)', token_value)
                if match:
                    current_font_id = int(match.group(1))
                    font_name = ''
                continue

            if current_font_id is None or token_type not in {'TEXT', 'CMDPARAM'}:
                continue

            font_name += token_value
            if ';' in font_name:
                name, font_name = font_name.split(';', 1)
                name = name.strip()
                if name:
                    fonts[current_font_id] = name
                current_font_id = None

        if 0 not in fonts:
            fonts[0] = self.DEFAULT_FONT_FAMILY
        return fonts

    def parseRTFColorTable(self, structure):
        color_group = self.findRTFGroup(structure, 'colortbl')
        if color_group is None:
            return {0: self.DEFAULT_TEXT_COLOR}

        entries = []
        current_color: dict[str, int | None] = {
            "red": None,
            "green": None,
            "blue": None,
        }
        saw_rgb = False

        for token_type, token_value in self.flattenRTFTokens(color_group):
            if token_type == 'RTFCMD':
                match = re.fullmatch(r'(red|green|blue)(\d+)(;*)', token_value)
                if match:
                    current_color[match.group(1)] = int(match.group(2))
                    saw_rgb = True
                    for _ in range(match.group(3).count(';')):
                        red = current_color["red"] or 0
                        green = current_color["green"] or 0
                        blue = current_color["blue"] or 0
                        entries.append(f"#{red:02x}{green:02x}{blue:02x}")
                        current_color = {"red": None, "green": None, "blue": None}
                        saw_rgb = False
                continue

            if token_type not in {'TEXT', 'CMDPARAM'}:
                continue

            for _ in range(token_value.count(';')):
                if saw_rgb:
                    red = current_color["red"] or 0
                    green = current_color["green"] or 0
                    blue = current_color["blue"] or 0
                    entries.append(f"#{red:02x}{green:02x}{blue:02x}")
                else:
                    entries.append(self.DEFAULT_TEXT_COLOR)
                current_color = {"red": None, "green": None, "blue": None}
                saw_rgb = False

        if not entries:
            entries.append(self.DEFAULT_TEXT_COLOR)
        return dict(enumerate(entries))

    def extractRTFImageHex(self, structure):
        hex_chunks = []
        for token_type, token_value in self.flattenRTFTokens(structure):
            if token_type not in {'TEXT', 'CMDPARAM'}:
                continue

            if token_value.strip() == '':
                continue

            if re.fullmatch(r'[0-9a-fA-F\s]+', token_value):
                hex_chunks.append(token_value)

        return ''.join(hex_chunks)

    def createEmbeddedImage(self, index, pil_image):
        source_image = pil_image.copy()
        tk_image = ImageTk.PhotoImage(source_image)
        self.tkinter_imagelist.append(tk_image)
        embedded_name = self.text.image_create(index, image=tk_image)
        self.embedded_images[embedded_name] = {
            "original": source_image,
            "photo": tk_image,
        }
        return embedded_name

    def createEmbeddedFile(self, index, filename, data):
        """Insert a self-contained attachment widget into the text document."""
        filename = filename.replace('\\', '/').rsplit('/', 1)[-1] or 'attachment.bin'
        label = tk.Label(
            self.text.widget,
            text=f'\U0001f4ce {filename}',
            cursor='hand2',
            relief='groove',
            borderwidth=1,
            padx=5,
            pady=2,
        )
        self.text.window_create(index, window=label)
        embedded_name = str(label)
        attachment = data if isinstance(data, Attachment) else Attachment(filename, data=bytes(data), owner=self.active_document)
        attachment['widget'] = label
        self.embedded_files[embedded_name] = attachment
        label.bind('<Double-1>', lambda _event, name=embedded_name: self.openEmbeddedFile(name))
        self.bindContextMenu(
            label,
            lambda event, name=embedded_name: self.showEmbeddedFileMenu(event, name),
        )
        self.markCurrentDocumentModified()
        self.scheduleTableLayoutRefresh()
        return embedded_name

    def createHorizontalRule(self, index):
        """Create a full-width horizontal rule embedded in the document."""
        background = self.text.widget.cget('background')
        rule = tk.Canvas(
            self.text.widget,
            height=self.HORIZONTAL_RULE_HEIGHT,
            width=1,
            background=background,
            borderwidth=0,
            highlightthickness=0,
            takefocus=False,
        )
        line = rule.create_line(
            0,
            self.HORIZONTAL_RULE_HEIGHT // 2,
            1,
            self.HORIZONTAL_RULE_HEIGHT // 2,
            fill=self.HORIZONTAL_RULE_COLOR,
            width=1,
        )
        self.text.window_create(index, window=rule, align='center', pady=3)
        embedded_name = str(rule)
        self.horizontal_rules[embedded_name] = {
            'widget': rule,
            'line': line,
        }
        self.scheduleHorizontalRuleLayoutRefresh()
        return embedded_name

    def horizontalRulesInRange(self, start, finish):
        """Return registered horizontal-rule names and indices in a range."""
        return [
            (token_value, self.text.index(token_index))
            for token_type, token_value, token_index in self.text.dump(start, finish)
            if token_type == 'window' and token_value in self.horizontal_rules
        ]

    def beforeDocumentTextDelete(self, editor, start, finish):
        """Capture horizontal rules before a Text.delete call destroys them."""
        document = self.open_documents.get(str(editor))
        if (
            document is None
            or document is not self.active_document
            or document.loading
        ):
            return None

        start = editor.index(start)
        finish = (
            editor.index(f'{start}+1c')
            if finish is None
            else editor.index(finish)
        )
        rules = self.horizontalRulesInRange(start, finish)
        if not rules:
            return None

        editor.edit_separator()
        return (
            document,
            rules,
            self.formattingHistoryDigest(),
            bool(editor.edit_modified()),
        )

    def afterDocumentTextDelete(self, delete_context):
        """Record a completed deletion that contained horizontal rules."""
        if delete_context is None:
            return None

        document, rules, text_before, modified_before = delete_context
        if document is not self.active_document or document.loading:
            return None

        live_rule_names = {
            token_value
            for token_type, token_value, _token_index
            in self.text.dump('1.0', 'end')
            if token_type == 'window'
        }
        deleted_rule_indices = [
            rule_index
            for rule_name, rule_index in rules
            if rule_name not in live_rule_names
        ]
        if not deleted_rule_indices:
            return None

        self.text.edit_separator()
        self.markCurrentDocumentModified()
        document.formatting_undo_stack.append(HorizontalRuleHistoryEntry(
            rule_indices=deleted_rule_indices,
            text_before=text_before,
            text_after=self.formattingHistoryDigest(),
            baseline_hash=document.content_hash,
            modified_before=modified_before,
            modified_after=bool(self.text.edit_modified()),
        ))
        document.formatting_redo_stack.clear()
        self.scheduleHorizontalRuleLayoutRefresh()
        return None

    def deleteHorizontalRuleFromKey(self, event):
        """Route Backspace/Delete through managed history when they hit a rule."""
        selected_range = self.selectedTextRange(show_error=False)
        if selected_range is not None:
            start, finish = selected_range
        else:
            insertion_index = self.text.index('insert')
            if event.keysym == 'BackSpace':
                if self.text.compare(insertion_index, '==', '1.0'):
                    return None
                start = self.text.index(f'{insertion_index}-1c')
                finish = insertion_index
            else:
                start = insertion_index
                finish = self.text.index(f'{insertion_index}+1c')

        if not self.horizontalRulesInRange(start, finish):
            return None

        self.text.delete(start, finish)
        self.scheduleToolbarStyleUpdate()
        self.scheduleCenteredTextLayoutRefresh()
        self.scheduleTableLayoutRefresh()
        return 'break'

    def restoreHorizontalRuleHistoryEntry(self, entry, redo):
        """Replay deletion of embedded rules around Tk's text-only history."""
        try:
            if redo:
                self.text.edit_redo()
            else:
                self.text.edit_undo()
        except tk.TclError:
            pass

        if not redo:
            for rule_index in entry.rule_indices:
                self.createHorizontalRule(rule_index)

        modified = entry.modified_after if redo else entry.modified_before
        self.refreshHorizontalRuleLayout()
        self.restoreDocumentModifiedState(modified, entry.baseline_hash)
        self.scheduleToolbarStyleUpdate()
        self.scheduleCenteredTextLayoutRefresh()
        self.scheduleTableLayoutRefresh()
        self.scheduleHorizontalRuleLayoutRefresh()
        return None

    def horizontalRuleWidth(self, token_index=None):
        """Return the usable width of the active document."""
        widget_width = self.text.winfo_width()
        if widget_width <= 1:
            self.text.update_idletasks()
            widget_width = self.text.winfo_width()

        border = int(self.text.widget.cget('borderwidth'))
        highlight = int(self.text.widget.cget('highlightthickness'))
        padding = int(self.text.widget.cget('padx'))
        left_margin = border + highlight + padding

        # Use the same margin on both sides so the line spans the document's
        # usable width without causing an otherwise wrapped line to overflow.
        return max(1, widget_width - (2 * left_margin) - 1)

    def refreshHorizontalRuleLayout(self):
        """Resize every horizontal rule in the active document."""
        live_rules = set()
        for token_type, token_value, token_index in self.text.dump('1.0', 'end'):
            if token_type != 'window' or token_value not in self.horizontal_rules:
                continue

            live_rules.add(token_value)
            rule_data = self.horizontal_rules[token_value]
            rule = rule_data['widget']
            if not rule.winfo_exists():
                continue

            width = self.horizontalRuleWidth(token_index)
            rule.configure(width=width)
            rule.coords(
                rule_data['line'],
                0,
                self.HORIZONTAL_RULE_HEIGHT // 2,
                width,
                self.HORIZONTAL_RULE_HEIGHT // 2,
            )

        # Tk destroys embedded widgets when their document range is deleted.
        # Remove those stale references while retaining temporarily unmapped
        # widgets that may still participate in an undo operation.
        for embedded_name in list(self.horizontal_rules):
            rule = self.horizontal_rules[embedded_name]['widget']
            if embedded_name not in live_rules and not rule.winfo_exists():
                self.horizontal_rules.pop(embedded_name, None)
        return None

    def scheduleHorizontalRuleLayoutRefresh(self, event=None):
        if self.horizontal_rule_layout_after_id is None:
            self.horizontal_rule_layout_after_id = self.window.after_idle(
                self.runScheduledHorizontalRuleLayoutRefresh
            )
        return None

    def cancelScheduledHorizontalRuleLayoutRefresh(self, event=None):
        if self.horizontal_rule_layout_after_id is not None:
            try:
                self.window.after_cancel(self.horizontal_rule_layout_after_id)
            except tk.TclError:
                pass
            self.horizontal_rule_layout_after_id = None
        return None

    def runScheduledHorizontalRuleLayoutRefresh(self):
        self.horizontal_rule_layout_after_id = None
        return self.refreshHorizontalRuleLayout()

    def insertHorizontalRule(self, event=None):
        """Insert a horizontal rule on its own line at the text cursor."""
        if self.text.tag_ranges('sel'):
            self.text.delete('sel.first', 'sel.last')

        self.text.edit_separator()
        insertion_index = self.text.index('insert')
        line_start = self.text.index(f'{insertion_index} linestart')
        if self.text.compare(insertion_index, '!=', line_start):
            self.insertStyledText('insert', '\n', self.typing_style)

        self.createHorizontalRule('insert')
        self.insertStyledText('insert', '\n', self.typing_style)
        self.text.edit_separator()
        self.refreshHorizontalRuleLayout()
        self.text.see('insert')
        self.text.focus_set()
        self.markCurrentDocumentModified()
        self.updateToolbarStyleFromSelection()
        return 'break'

    def showEmbeddedFileMenu(self, event, embedded_name):
        previous = getattr(self, 'attachment_context_menu', None)
        if previous is not None:
            previous.destroy()
        menu = tk.Menu(self.window, tearoff=False)
        self.attachment_context_menu = menu
        menu.add_command(label='Copy attachment', command=lambda: self.copyEmbeddedFile(embedded_name))
        menu.add_command(label='Open attachment', command=lambda: self.openEmbeddedFile(embedded_name))
        menu.add_separator()
        menu.add_command(
            label='Calculate SHA-1 hash',
            command=lambda: self.calculateEmbeddedFileSha1(embedded_name),
        )
        return self.postContextMenu(menu, event)

    def calculateEmbeddedFileSha1(self, embedded_name):
        """Calculate and display the SHA-1 digest of an embedded attachment."""
        attachment = self.embedded_files.get(embedded_name)
        if attachment is None:
            return None

        digest = hashlib.sha1(attachment['data']).hexdigest()
        self.showSha1HashDialog(attachment['filename'], digest)
        return digest

    def showSha1HashDialog(self, filename, digest):
        """Show a selectable SHA-1 digest with an explicit copy action."""
        dialog = tk.Toplevel(self.window)
        dialog.title('SHA-1 hash')
        dialog.transient(self.window)
        dialog.resizable(False, False)

        content = ttk.Frame(dialog, padding=12)
        content.grid(row=0, column=0, sticky='nsew')
        ttk.Label(content, text=filename).grid(
            row=0,
            column=0,
            columnspan=2,
            sticky='w',
            pady=(0, 8),
        )

        digest_entry = ttk.Entry(content, width=42)
        digest_entry.insert(0, digest)
        digest_entry.configure(state='readonly')
        digest_entry.grid(row=1, column=0, columnspan=2, sticky='ew')

        copy_button = ttk.Button(content, text='Copy')

        def copy_digest():
            self.copySha1Hash(digest)
            copy_button.configure(text='Copied!')

        copy_button.configure(command=copy_digest)
        copy_button.grid(row=2, column=0, sticky='e', padx=(0, 6), pady=(10, 0))
        ttk.Button(content, text='Close', command=dialog.destroy).grid(
            row=2,
            column=1,
            sticky='w',
            pady=(10, 0),
        )

        digest_entry.focus_set()
        digest_entry.selection_range(0, 'end')
        dialog.bind('<Escape>', lambda _event: dialog.destroy())
        return dialog

    def copySha1Hash(self, digest):
        """Copy a SHA-1 digest as plain text."""
        self.window.clipboard_clear()
        self.window.clipboard_append(digest)
        return 'break'

    def materializeEmbeddedFile(self, embedded_name):
        attachment = self.embedded_files.get(embedded_name)
        if attachment is None:
            return None
        if attachment.get('opened_path') and os.path.isfile(attachment['opened_path']):
            return attachment['opened_path']
        folder = tempfile.mkdtemp(dir=self.attachment_tempdir.name)
        allow_current_user(folder)
        path = os.path.join(folder, encode_filename(attachment['filename']))
        with open(path, 'wb') as output:
            output.write(attachment['data'])
        return path

    def fileDropClipboardBytes(self, paths):
        # DROPFILES followed by a double-NUL-terminated UTF-16 path list.
        names = ('\0'.join(os.path.abspath(path) for path in paths) + '\0\0').encode('utf-16-le')
        return struct.pack('<IiiII', 20, 0, 0, 0, 1) + names

    def copyEmbeddedFile(self, embedded_name):
        path = self.materializeEmbeddedFile(embedded_name)
        if path is None:
            return None
        self.clip.open_clipboard()
        try:
            self.clip.clear_clipboard()
            self.clip.set_clipboard(self.fileDropClipboardBytes([path]), self.clip.FILES)
            preferred_drop_effect = self.clip.register_format('Preferred DropEffect')
            if preferred_drop_effect is not None:
                # DROPEFFECT_COPY: the temporary source must never be moved/deleted.
                self.clip.set_clipboard(struct.pack('<I', 1), preferred_drop_effect)
            filename_w = self.clip.register_format('FileNameW')
            if filename_w is not None:
                # The clipboard helper appends one byte; include the other half
                # of the UTF-16 NUL terminator in this payload.
                self.clip.set_clipboard(path.encode('utf-16-le') + b'\0', filename_w)
        finally:
            self.clip.close_clipboard()
        return 'break'

    def openEmbeddedFile(self, embedded_name):
        try:
            path = self.materializeEmbeddedFile(embedded_name)
            if path is None:
                return None
            attachment = self.embedded_files[embedded_name]
            attachment['opened_path'] = path
            stat = os.stat(path)
            attachment['opened_signature'] = (stat.st_mtime_ns, stat.st_size)
            self.openWithDefaultApplication(path)
        except (AttributeError, OSError, ValueError) as exc:
            messagebox.showerror('Could not open attachment', str(exc))
        return 'break'

    def syncOpenedAttachments(self):
        for document in list(self.open_documents.values()):
            live_windows = set(document.text.widget.window_names())
            for name in set(document.embedded_files) - live_windows:
                document.embedded_files.pop(name)['widget'].destroy()
            live_images = set(document.text.image_names())
            for name in set(document.embedded_images) - live_images:
                document.embedded_images.pop(name)
            document.tkinter_imagelist[:] = [image for image in document.tkinter_imagelist
                                             if str(image) in live_images]
            for attachment in document.embedded_files.values():
                path = attachment.get('opened_path')
                if not path:
                    continue
                try:
                    stat = os.stat(path)
                    signature = (stat.st_mtime_ns, stat.st_size)
                    if signature == attachment.get('opened_signature'):
                        continue
                    with open(path, 'rb') as source:
                        data = source.read()
                    stat = os.stat(path)
                    if signature != (stat.st_mtime_ns, stat.st_size):
                        continue  # An external save is still in progress.
                except OSError:
                    continue  # Locked/replaced files are retried next tick.
                attachment['data'] = data
                attachment['opened_signature'] = signature
                document.text.edit_modified(True)
                document.dirty = bool(document.path)
                self.updateDocumentTabTitle(document)

    def pollOpenedAttachments(self):
        self._attachment_after_id = None
        try:
            self.syncOpenedAttachments()
        finally:
            if self.window.winfo_exists():
                self._attachment_after_id = self.window.after(1000, self.pollOpenedAttachments)

    def findTkImageByName(self, image_name):
        for tk_image in self.tkinter_imagelist:
            if str(tk_image) == image_name:
                return tk_image
        return None

    def getPhotoImageForEmbeddedImage(self, embedded_name):
        image_data = self.embedded_images.get(embedded_name)
        if image_data is not None:
            return image_data["photo"]

        try:
            current_image_name = self.text.image_cget(embedded_name, 'image')
        except tk.TclError:
            current_image_name = embedded_name

        return self.findTkImageByName(current_image_name)

    def embeddedImageAtPoint(self, x, y):
        """Return the embedded image whose displayed bounds contain a point."""
        for _, token_value, token_index in self.text.dump('1.0', 'end', image=True):
            bbox = self.text.bbox(token_index)
            if bbox is None:
                continue

            bbox_x, bbox_y, bbox_width, bbox_height = bbox
            if (
                bbox_x <= x < bbox_x + bbox_width
                and bbox_y <= y < bbox_y + bbox_height
            ):
                return {
                    "name": token_value,
                    "index": token_index,
                    "bbox": bbox,
                }

        return None

    def copyEmbeddedImageToClipboard(self, embedded_name):
        """Copy one displayed embedded image to the native bitmap clipboard."""
        tk_image = self.getPhotoImageForEmbeddedImage(embedded_name)
        if tk_image is None:
            return None

        image_bytes = io.BytesIO()
        ImageTk.getimage(tk_image).save(image_bytes, 'DIB')

        self.clip.open_clipboard()
        try:
            self.clip.clear_clipboard()
            self.clip.set_clipboard(image_bytes.getvalue(), self.clip.BITMAP)
        finally:
            self.clip.close_clipboard()

        return 'break'

    def copyContextImageToClipboard(self):
        """Copy the image targeted by the most recent document context menu."""
        embedded_name = getattr(self, 'context_image_name', None)
        if embedded_name is None:
            return None
        return self.copyEmbeddedImageToClipboard(embedded_name)

    def resizeEmbeddedImage(self, embedded_name, width, height):
        width = max(self.IMAGE_RESIZE_MIN_SIZE, int(round(width)))
        height = max(self.IMAGE_RESIZE_MIN_SIZE, int(round(height)))

        image_data = self.embedded_images.get(embedded_name)
        if image_data is None:
            current_photo = self.getPhotoImageForEmbeddedImage(embedded_name)
            if current_photo is None:
                return None

            image_data = {
                "original": ImageTk.getimage(current_photo).copy(),
                "photo": current_photo,
            }
            self.embedded_images[embedded_name] = image_data

        original_image = image_data["original"]
        resampling_filter = getattr(
            getattr(Image, "Resampling", Image),
            "LANCZOS",
            3,
        )
        resized_image = original_image.resize((width, height), resampling_filter)
        resized_photo = ImageTk.PhotoImage(resized_image)
        old_photo = image_data["photo"]

        self.text.image_configure(embedded_name, image=resized_photo)
        image_data["photo"] = resized_photo
        self.tkinter_imagelist.append(resized_photo)
        if old_photo in self.tkinter_imagelist:
            self.tkinter_imagelist.remove(old_photo)

        self.markCurrentDocumentModified()
        return resized_photo

    def imageResizeHandleAtPoint(self, x, y, bbox):
        bbox_x, bbox_y, bbox_width, bbox_height = bbox
        handle_size = self.IMAGE_RESIZE_HANDLE_SIZE
        near_left = abs(x - bbox_x) <= handle_size
        near_right = abs(x - (bbox_x + bbox_width)) <= handle_size
        near_top = abs(y - bbox_y) <= handle_size
        near_bottom = abs(y - (bbox_y + bbox_height)) <= handle_size

        if not (near_left or near_right or near_top or near_bottom):
            return None

        if near_left and near_top:
            return 'nw'
        if near_right and near_top:
            return 'ne'
        if near_left and near_bottom:
            return 'sw'
        if near_right and near_bottom:
            return 'se'
        if near_left:
            return 'w'
        if near_right:
            return 'e'
        if near_top:
            return 'n'
        if near_bottom:
            return 's'

        return None

    def imageResizeHitAtPoint(self, x, y):
        for _, token_value, token_index in self.text.dump('1.0', 'end', image=True):
            bbox = self.text.bbox(token_index)
            if bbox is None:
                continue

            bbox_x, bbox_y, bbox_width, bbox_height = bbox
            handle_size = self.IMAGE_RESIZE_HANDLE_SIZE
            if not (
                bbox_x - handle_size <= x <= bbox_x + bbox_width + handle_size
                and bbox_y - handle_size <= y <= bbox_y + bbox_height + handle_size
            ):
                continue

            handle = self.imageResizeHandleAtPoint(x, y, bbox)
            if handle is None:
                continue

            return {
                "name": token_value,
                "index": token_index,
                "bbox": bbox,
                "handle": handle,
            }

        return None

    def imageResizeCursor(self, handle):
        if handle in {'e', 'w'}:
            return 'sb_h_double_arrow'
        if handle in {'n', 's'}:
            return 'sb_v_double_arrow'
        if handle in {'nw', 'se'}:
            return 'size_nw_se'
        if handle in {'ne', 'sw'}:
            return 'size_ne_sw'
        return ''

    def configureTextCursor(self, cursor, force=False):
        cursor = cursor or self.TEXT_CURSOR
        if (
            cursor == self.TEXT_CURSOR
            and self.format_painter_style is not None
            and self.format_painter_document is self.active_document
        ):
            cursor = self.FORMAT_PAINTER_CURSOR
        if not force and cursor == self.current_text_cursor:
            return None

        try:
            self.text.configure(cursor=cursor)
        except tk.TclError:
            self.text.configure(cursor='fleur')

        self.current_text_cursor = cursor

    def updateImageResizeCursor(self, event):
        if self.image_resize_state is not None:
            return None

        hit = self.imageResizeHitAtPoint(event.x, event.y)
        if hit:
            cursor = self.imageResizeCursor(hit["handle"])
        else:
            pointer_index = self.text.index(f'@{event.x},{event.y}')
            cursor = (
                self.HYPERLINK_CURSOR
                if self.hyperlinkTagAt(pointer_index) or self.checklistItemAtPoint(event.x, event.y)
                else self.TEXT_CURSOR
            )
        self.configureTextCursor(cursor)
        return None

    def beginImageResize(self, event):
        hit = self.imageResizeHitAtPoint(event.x, event.y)
        if hit is None:
            self.image_resize_state = None
            return None

        photo_image = self.getPhotoImageForEmbeddedImage(hit["name"])
        if photo_image is None:
            return None

        pil_image = ImageTk.getimage(photo_image)
        width, height = pil_image.size
        self.image_resize_state = {
            "name": hit["name"],
            "index": hit["index"],
            "handle": hit["handle"],
            "start_x": event.x,
            "start_y": event.y,
            "start_width": width,
            "start_height": height,
        }
        self.text.mark_set('insert', hit["index"])
        return 'break'

    def calculateImageResizeSize(self, resize_state, current_x, current_y, preserve_aspect):
        handle = resize_state["handle"]
        width = resize_state["start_width"]
        height = resize_state["start_height"]
        dx = current_x - resize_state["start_x"]
        dy = current_y - resize_state["start_y"]

        if 'e' in handle:
            width += dx
        elif 'w' in handle:
            width -= dx

        if 's' in handle:
            height += dy
        elif 'n' in handle:
            height -= dy

        width = max(self.IMAGE_RESIZE_MIN_SIZE, width)
        height = max(self.IMAGE_RESIZE_MIN_SIZE, height)

        if preserve_aspect:
            aspect_ratio = resize_state["start_width"] / resize_state["start_height"]
            resizes_width = 'e' in handle or 'w' in handle
            resizes_height = 'n' in handle or 's' in handle

            if resizes_width and not resizes_height:
                height = width / aspect_ratio
            elif resizes_height and not resizes_width:
                width = height * aspect_ratio
            else:
                width_scale = width / resize_state["start_width"]
                height_scale = height / resize_state["start_height"]
                if abs(width_scale - 1) >= abs(height_scale - 1):
                    height = width / aspect_ratio
                else:
                    width = height * aspect_ratio

        return (
            max(self.IMAGE_RESIZE_MIN_SIZE, int(round(width))),
            max(self.IMAGE_RESIZE_MIN_SIZE, int(round(height))),
        )

    def dragImageResize(self, event):
        if self.image_resize_state is None:
            return None

        width, height = self.calculateImageResizeSize(
            self.image_resize_state,
            event.x,
            event.y,
            bool(event.state & 0x0001),
        )
        self.resizeEmbeddedImage(self.image_resize_state["name"], width, height)
        return 'break'

    def finishImageResize(self, event):
        if self.image_resize_state is None:
            return None

        self.image_resize_state = None
        self.updateImageResizeCursor(event)
        return 'break'

    def displayRTFImageGroup(self, structure, insertion_index='end'):
        img_buildout_hex = self.extractRTFImageHex(structure)

        if img_buildout_hex == '':
            return None

        try:
            imgdata = io.BytesIO(bytes.fromhex(img_buildout_hex.replace('\r', '').replace('\n', '').replace(' ', '')))
            img = Image.open(imgdata)
        except (OSError, ValueError) as exc:
            print(f'ERROR: Could not load embedded image: {exc}')
            return None

        self.createEmbeddedImage(insertion_index, img)

        return None

    def applyRTFCommandToStyle(self, command, style, insertion_index='end'):
        if command == 'par':
            self.insertStyledText(insertion_index, '\n', style)
            return style

        if command == 'tab':
            self.insertStyledText(insertion_index, '\t', style)
            return style

        if command == 'pard':
            style["alignment"] = "left"
            return style

        if command == 'plain':
            return self.defaultTextStyle()

        if command == 'qc':
            style["alignment"] = "center"
            return style

        if command == 'ql':
            style["alignment"] = "left"
            return style

        bold_match = re.fullmatch(r'b(0?)', command)
        if bold_match:
            style["bold"] = bold_match.group(1) != "0"
            return style

        italic_match = re.fullmatch(r'i(0?)', command)
        if italic_match:
            style["italic"] = italic_match.group(1) != "0"
            return style

        underline_match = re.fullmatch(r'ul(0|none)?', command)
        if underline_match:
            style["underline"] = underline_match.group(1) not in {"0", "none"}
            return style

        color_match = re.fullmatch(r'(cf|highlight)(\d+)', command)
        if color_match:
            control_word, index = color_match.groups()
            property_name = 'color' if control_word == 'cf' else 'highlight'
            style[property_name] = self.color_table.get(int(index))
            return style

        font_match = re.fullmatch(r'f(\d+)', command)
        if font_match:
            style["font_family"] = self.font_table.get(
                int(font_match.group(1)),
                self.DEFAULT_FONT_FAMILY,
            )
            return style

        size_match = re.fullmatch(r'fs(\d+)', command)
        if size_match:
            style["font_size"] = max(1, round(int(size_match.group(1)) / 2))
            return style

        return style

    def displayNestedRTFStructure(self, structure, insertion_index='end'):
        self.font_table = self.parseRTFFontTable(structure)
        self.color_table = self.parseRTFColorTable(structure)
        self._displayNestedRTFStructure(
            structure,
            self.defaultTextStyle(),
            insertion_index,
        )

    def _displayNestedRTFStructure(self, structure, style, insertion_index='end'):
        first_command = self.firstRTFCommand(structure)
        if first_command in {'fonttbl', 'colortbl'}:
            return None

        # Field instructions are hidden metadata. Clipboard RTF generated by
        # SuperText includes a standard HYPERLINK field around the custom link
        # group so external editors recognize it; only the field result should
        # be displayed when that RTF is pasted back into SuperText.
        if self.hasDirectRTFCommand(structure, 'fldinst'):
            return None

        if first_command == 'pict':
            return self.displayRTFImageGroup(structure, insertion_index)

        if self.hasDirectRTFCommand(structure, 'supertextlink'):
            return self.displayRTFHyperlinkGroup(
                structure,
                style,
                insertion_index,
            )

        if self.hasDirectRTFCommand(structure, 'supertextfile'):
            return self.displayRTFFileGroup(structure, insertion_index)

        if self.hasDirectRTFCommand(structure, 'supertexthr'):
            return self.createHorizontalRule(insertion_index)

        if self.hasDirectRTFCommand(structure, 'supertextascii'):
            return self.text.boxes.load(insertion_index, self.customRTFGroupValue(structure, 'supertextascii'))

        current_style = style.copy()
        text_parts = []
        def flush_text():
            if text_parts:
                self.insertStyledText(insertion_index, ''.join(text_parts), current_style)
                text_parts.clear()
        for token in structure:
            if isinstance(token, list):
                flush_text()
                self._displayNestedRTFStructure(
                    token,
                    current_style.copy(),
                    insertion_index,
                )
                continue

            token_type, token_value = token
            if token_type in {'TEXT', 'CMDPARAM'}:
                text_parts.append(token_value)
            elif token_type == 'RTFCMD':
                flush_text()
                current_style = self.applyRTFCommandToStyle(
                    token_value,
                    current_style,
                    insertion_index,
                )
            else:
                print('ERROR: UNKNOWN PARSE TOKEN TO DISPLAY')
                print(token)

        flush_text()
        return None

    def customRTFGroupValue(self, structure, command):
        group = structure if self.hasDirectRTFCommand(structure, command) else self.findRTFGroup(structure, command)
        if group is None:
            group = self.findRTFGroupWithDirectCommand(structure, command)
        if group is None:
            return ''
        return ''.join(
            value for kind, value in self.flattenRTFTokens(group)
            if kind in {'TEXT', 'CMDPARAM'} and value.strip()
        )

    def validateRTFObjects(self, structure):
        """Reject damaged custom objects before replacing any current text."""
        try:
            if self.hasDirectRTFCommand(structure, 'supertextascii'):
                AsciiBoxes.decode(self.customRTFGroupValue(structure, 'supertextascii'))
                return
            if self.hasDirectRTFCommand(structure, 'supertextfile'):
                bytes.fromhex(self.customRTFGroupValue(structure, 'supertextfilename')).decode('utf-8')
                reference = self.customRTFGroupValue(structure, 'supertextfileref')
                if reference:
                    if not BLOB_NAME.fullmatch(reference):
                        raise ValueError('Invalid attachment reference')
                else:
                    encoded = self.customRTFGroupValue(structure, 'supertextdata')
                    if len(encoded) % 2 or not re.fullmatch('[0-9a-fA-F]*', encoded):
                        raise ValueError('Invalid attachment data')
                return
            for token in structure:
                if isinstance(token, list):
                    self.validateRTFObjects(token)
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            raise RTFParseError(f'Invalid embedded object: {exc}') from exc

    def displayRTFFileGroup(self, structure, insertion_index='end'):
        try:
            filename = bytes.fromhex(self.customRTFGroupValue(structure, 'supertextfilename')).decode('utf-8')
            reference = self.customRTFGroupValue(structure, 'supertextfileref')
            data = Attachment(filename, hex_data=self.customRTFGroupValue(structure, 'supertextdata'),
                              reference=reference or None, owner=self.active_document)
            if reference:
                data.blob_path()  # Validate references without opening the blob.
        except (ValueError, UnicodeDecodeError) as exc:
            raise RTFParseError(f'Could not decode embedded file: {exc}') from exc
        return self.createEmbeddedFile(insertion_index, filename, data)

    def displayRTFHyperlinkGroup(self, structure, style, insertion_index='end'):
        display_group = self.findRTFGroup(structure, 'supertextdisplay')
        if display_group is None:
            return None

        if insertion_index == 'end':
            start = self.text.index('end-1c')
        else:
            start = self.text.index(insertion_index)

        # Always retain the visible text if metadata from a damaged or newer
        # link group cannot be decoded.
        self._displayNestedRTFStructure(
            display_group,
            style.copy(),
            insertion_index,
        )
        if insertion_index == 'end':
            finish = self.text.index('end-1c')
        else:
            finish = self.text.index(insertion_index)

        try:
            kind_hex = self.customRTFGroupValue(
                structure,
                'supertextlinktype',
            )
            target_hex = self.customRTFGroupValue(
                structure,
                'supertexttarget',
            )
            kind = bytes.fromhex(kind_hex).decode('utf-8')
            target = bytes.fromhex(target_hex).decode('utf-8')
        except (ValueError, UnicodeDecodeError):
            return None

        if self.text.compare(start, '<', finish) and target:
            tag = self.createHyperlinkTag(kind, target)
            self.text.tag_add(tag, start, finish)
            return tag
        return None

    def confirmDocumentReplacement(self, document):
        self.captureActiveDocumentState()
        if not document.dirty:
            return True

        answer = messagebox.askyesnocancel(
            'Save changes?',
            f'Save changes to {self.documentTabTitle(document).lstrip("* ")} before viewing another note?',
        )
        if answer is None:
            if document.relative_path:
                self.selectNodePath(document.relative_path, open_document=False)
            return False
        if answer:
            self.activateDocument(document)
            return self.writeCurrentDocument(show_confirmation=False)
        return True

    def readNoteFile(self, path):
        try:
            try:
                with open(path, 'r', encoding='utf-8') as fi:
                    return fi.read()
            except UnicodeDecodeError:
                with open(path, 'r') as fi:
                    return fi.read()
        except (OSError, UnicodeError) as exc:
            messagebox.showerror('Error Reading Node', f'Could not read node file: {exc}', parent=self.window)
            return None

    def parseNoteForOpening(self, data):
        try:
            rt = RTFParser(data).parseme()
            self.validateRTFObjects(rt)
        except RTFParseError as exc:
            messagebox.showerror('Error Reading Node', f'Could not parse node RTF: {exc}', parent=self.window)
            return None

        if not self.isSupportedRTF(rt):
            messagebox.showerror('Error Reading Node', 'Unsupported RTF header', parent=self.window)
            return None
        return rt

    def tryReadShowRTF(
        self,
        event,
        open_in_new_tab=True,
        force_new_tab=False,
        reuse_open_tab=True,
    ): # event is not used
        selection = self.selected_node = self.tree.selection()[0] if len(self.tree.selection()) != 0 else ''
        
        if len(selection) == 0: # if nothing is selected
            return None

        sel_path = self.get_node_path(selection)
        
        if sel_path == '':
            return None

        self.activateMainEditor()
        node_path = self.resolveNodePath(sel_path) + '.rtf'
        normalized_path = self.normalizedDocumentPath(node_path)
        active_document_matches = (
            self.active_document is not None
            and self.normalizedDocumentPath(self.active_document.path) == normalized_path
        )
        if active_document_matches and not force_new_tab:
            return self.active_document

        open_document = self.open_documents_by_path.get(normalized_path)
        if open_document is not None and reuse_open_tab and not force_new_tab:
            self.selectDocumentTab(open_document)
            return open_document

        cloned_modified_document = False
        source = self.active_document if active_document_matches else self.findOpenDocument(normalized_path)
        if source is not None:
            snapshot = self.snapshotOpenDocument(source)
            if snapshot is None:
                return None
            data, cloned_modified_document = snapshot
        else:
            data = self.readNoteFile(node_path)
            if data is None:
                return None

        rt = self.parseNoteForOpening(data)
        if rt is None:
            return None

        document = self.active_document
        can_reuse_placeholder = (
            document is not None
            and not document.path
            and self.text.get('1.0', 'end-1c') == ''
        )
        if open_in_new_tab and not can_reuse_placeholder:
            document = self.createDocumentTab(node_path, sel_path)
        else:
            if document is None:
                document = self.createDocumentTab()
            elif document.path and not self.confirmDocumentReplacement(document):
                return None

            if document.path:
                self.unregisterOpenDocumentPath(document)
            document.path = node_path
            document.relative_path = sel_path
            self.registerOpenDocumentPath(document)

        document.loading = True
        self.resetDocumentState(document)
        self.activateDocument(document)

        try:
            self.clearDocumentResources(document)
            document.wrap_text = self.wrap_preferences.get(self.normalizeNoteOrderPath(document.relative_path), True)
            document.text.set_wrap(document.wrap_text)
            self.wrap_text_var.set(document.wrap_text)
            self.text.delete('1.0', 'end')
            self.text.edit_reset()
            self.displayNestedRTFStructure(rt)
            # A loaded note starts with a clean undo and modified-state baseline.
            self.text.edit_reset()
            self.text.edit_modified(False)
            document.dirty = False
            document.content_hash = self.documentContentHash(data)
            self.updateToolbarStyleFromSelection()
            self.captureActiveDocumentState()
            self.updateDocumentTabTitle(document)
        finally:
            document.loading = False

        if cloned_modified_document:
            self.text.edit_modified(True)
            document.dirty = True
            self.captureActiveDocumentState()
            self.updateDocumentTabTitle(document)

        return document

    def findOpenDocument(self, normalized_path):
        copies = [doc for doc in self.open_documents.values()
                  if self.normalizedDocumentPath(doc.path) == normalized_path]
        return next((doc for doc in copies if doc.text.edit_modified()), None) or next(iter(copies), None)

    def isSupportedRTF(self, rt):
        if len(rt) < 3:
            return False

        if rt[0] != ('RTFCMD', 'rtf1') or rt[1] != ('RTFCMD', 'ansi'):
            return False

        has_paragraph_defaults = any(
            token == ('RTFCMD', 'pard')
            for token in rt
            if isinstance(token, tuple)
        )
        has_font_table = self.findRTFGroup(rt, 'fonttbl') is not None

        return has_paragraph_defaults and has_font_table

    def escapeRTFText(self, txt):
        txt = txt.replace('\\', '\\\\').replace('{', r'\{').replace('}', r'\}')
        txt = txt.replace('\t', r'{\tab }')
        txt = txt.replace('\n', r'{\par }')
        return ''.join([fr"\u{ord(c)}?" if ord(c) > 0x7F else c for c in txt])

    def escapeRTFFontName(self, font_name):
        return self.escapeRTFText(font_name).replace(';', '').strip() or self.DEFAULT_FONT_FAMILY

    def assignRTFFontId(self, font_ids, font_family):
        font_family = font_family or self.DEFAULT_FONT_FAMILY
        if font_family not in font_ids:
            font_ids[font_family] = len(font_ids)
        return font_ids[font_family]

    def assignRTFColorId(self, color_ids, color):
        color = self.normalizeColor(color)
        if color is None:
            return 0
        if color not in color_ids:
            color_ids[color] = len(color_ids) + 1
        return color_ids[color]

    def buildRTFHeader(self, font_ids, color_ids):
        fonts_by_id = sorted(font_ids.items(), key=lambda item: item[1])
        font_table = ''.join(
            rf'{{\f{font_id}\fswiss {self.escapeRTFFontName(font_family)};}}'
            for font_family, font_id in fonts_by_id
        )

        header = r'{\rtf1\ansi\deff0' + r'{\fonttbl' + font_table + '}'

        if color_ids:
            colors_by_id = sorted(color_ids.items(), key=lambda item: item[1])
            color_table = ';'
            for color, _ in colors_by_id:
                red = int(color[1:3], 16)
                green = int(color[3:5], 16)
                blue = int(color[5:7], 16)
                color_table += rf'\red{red}\green{green}\blue{blue};'
            header += r'{\colortbl ' + color_table + '}'

        header += rf'\pard\f0\fs{self.DEFAULT_FONT_SIZE * 2} '
        return header

    def styleRTFCommandPrefix(self, style, font_ids, color_ids):
        commands = []
        style = {**self.defaultTextStyle(), **style}

        font_id = self.assignRTFFontId(font_ids, style["font_family"])
        if font_id != 0:
            commands.append(rf'\f{font_id}')

        font_size = int(style["font_size"])
        if font_size != self.DEFAULT_FONT_SIZE:
            commands.append(rf'\fs{font_size * 2}')

        color_id = self.assignRTFColorId(color_ids, style["color"])
        if color_id != 0:
            commands.append(rf'\cf{color_id}')

        highlight_id = self.assignRTFColorId(color_ids, style["highlight"])
        if highlight_id != 0:
            commands.append(rf'\highlight{highlight_id}')

        if style["bold"]:
            commands.append(r'\b')

        if style["italic"]:
            commands.append(r'\i')

        if style["underline"]:
            commands.append(r'\ul')

        if style["alignment"] == "center":
            commands.append(r'\qc')

        return ''.join(commands)

    def currentDumpStyle(self, active_style_tags):
        style = self.defaultTextStyle()
        for tag in active_style_tags:
            if tag in self.style_tags:
                style.update(self.style_tags[tag])
        return style

    def hyperlinkRTFGroupPrefix(self, link, standard_hyperlink=False):
        kind_hex = link['kind'].encode('utf-8').hex()
        target_hex = link['target'].encode('utf-8').hex()
        custom_prefix = (
            r'{\supertextlink'
            r'{\*\supertextlinktype ' + kind_hex + '}'
            r'{\*\supertexttarget ' + target_hex + '}'
            r'{\supertextdisplay '
        )
        if not standard_hyperlink:
            return custom_prefix

        target = self.clipboardHyperlinkTarget(link)
        escaped_target = self.escapeRTFText(target).replace('"', r'\"')
        return (
            r'{\field{\*\fldinst HYPERLINK "'
            + escaped_target
            + r'"}{\fldrslt '
            + custom_prefix
        )

    def hyperlinkRTFGroupSuffix(self, standard_hyperlink=False):
        return '}}}}' if standard_hyperlink else '}}'

    def convertDumpToRTFBody(
        self,
        textContents,
        initial_style_tags=None,
        initial_hyperlink_tags=None,
        standard_hyperlinks=False,
        attachment_references=False,
    ):
        body = ''
        font_ids = {self.DEFAULT_FONT_FAMILY: 0}
        color_ids = {}
        active_style_tags = list(initial_style_tags or [])
        active_hyperlink_tags = list(initial_hyperlink_tags or [])
        active_padding_tags = []
        has_formatting = False

        for tag in active_hyperlink_tags:
            link = self.hyperlink_tags.get(tag)
            if link is not None:
                body += self.hyperlinkRTFGroupPrefix(
                    link,
                    standard_hyperlinks,
                )
                has_formatting = True

        for token_type, token_value, _ in textContents:
            if token_type == 'tagon' and self.isAlignmentPaddingTag(token_value):
                active_padding_tags.append(token_value)
                continue

            if token_type == 'tagoff' and token_value in active_padding_tags:
                active_padding_tags.remove(token_value)
                continue

            if token_type == 'tagon' and token_value in self.style_tags:
                # A dump that starts exactly at a tag boundary includes a
                # ``tagon`` event for a tag already captured at ``start``.
                # Keep the active tags unique so the matching ``tagoff`` fully
                # closes the style instead of leaking it into later text.
                if token_value not in active_style_tags:
                    active_style_tags.append(token_value)
                continue

            if token_type == 'tagoff' and token_value in active_style_tags:
                active_style_tags.remove(token_value)
                continue

            if token_type == 'tagon' and token_value in self.hyperlink_tags:
                if token_value not in active_hyperlink_tags:
                    # Tk can report an adjacent range's ``tagon`` before the
                    # previous range's ``tagoff`` at the same character.
                    # Normalize that boundary so custom link groups never
                    # become accidentally nested.
                    body += self.hyperlinkRTFGroupSuffix(
                        standard_hyperlinks,
                    ) * len(active_hyperlink_tags)
                    active_hyperlink_tags.clear()
                    body += self.hyperlinkRTFGroupPrefix(
                        self.hyperlink_tags[token_value],
                        standard_hyperlinks,
                    )
                    active_hyperlink_tags.append(token_value)
                    has_formatting = True
                continue

            if token_type == 'tagoff' and token_value in active_hyperlink_tags:
                # Hyperlinks created by the editor do not overlap. Closing the
                # active custom group here preserves the exact tagged range.
                active_hyperlink_tags.remove(token_value)
                body += self.hyperlinkRTFGroupSuffix(standard_hyperlinks)
                continue

            if token_type == 'image':
                real_image = self.getPhotoImageForEmbeddedImage(token_value)

                if real_image is None:
                    continue

                ibytes = io.BytesIO()
                shifted_img = ImageTk.getimage(real_image)
                imgx, imgy = shifted_img.size
                shifted_img.save(ibytes, 'PNG')
                body += r'{\pict\pngblip' + rf'\picw{int(imgx*self.rtf_img_factor)}\pich{int(imgy*self.rtf_img_factor)} ' + ibytes.getvalue().hex() + '}'
                continue

            if token_type == 'window' and token_value in self.embedded_files:
                attachment = self.embedded_files[token_value]
                filename_hex = attachment['filename'].encode('utf-8').hex()
                command, data_hex = attachment.rtf_data(attachment_references)
                body += (r'{\*\supertextfile '
                         r'{\supertextfilename ' + filename_hex + '}'
                         '{\\' + command + ' ' + data_hex + '}}')
                continue

            if token_type == 'window' and token_value in self.text.boxes.boxes:
                body += r'{\*\supertextascii ' + self.text.boxes.serialize(token_value) + '}'
                continue

            if token_type == 'window' and token_value in self.horizontal_rules:
                body += r'{\*\supertexthr }'
                continue

            if token_type != 'text':
                continue

            if active_padding_tags:
                continue

            text = self.escapeRTFText(token_value)
            style = self.currentDumpStyle(active_style_tags)
            style_prefix = self.styleRTFCommandPrefix(style, font_ids, color_ids)
            if style_prefix:
                has_formatting = True
                body += '{' + style_prefix + ' ' + text + '}'
            else:
                body += text

        body += self.hyperlinkRTFGroupSuffix(
            standard_hyperlinks,
        ) * len(active_hyperlink_tags)
        return body, font_ids, color_ids, has_formatting

    def rangeHasFormatting(self, start, finish):
        if any(tag in self.style_tags for tag in self.text.tag_names(start)):
            return True

        return any(
            self.text.tag_nextrange(tag, start, finish)
            for tag in self.style_tags
        )

    def dumpTextWithoutAlignmentPadding(self, dumped_text):
        active_padding_tags = []
        text_parts = []
        for token_type, token_value, _ in dumped_text:
            if token_type == 'tagon' and self.isAlignmentPaddingTag(token_value):
                active_padding_tags.append(token_value)
                continue

            if token_type == 'tagoff' and token_value in active_padding_tags:
                active_padding_tags.remove(token_value)
                continue

            if token_type == 'text' and not active_padding_tags:
                text_parts.append(token_value)

        return text_parts

    def expandTabbedLinesForPlainText(self, lines):
        split_lines = [line.split('\t') for line in lines]
        column_widths = []
        for parts in split_lines:
            for column_index, part in enumerate(parts[:-1]):
                if column_index == len(column_widths):
                    column_widths.append(0)
                column_widths[column_index] = max(column_widths[column_index], len(part))

        expanded_lines = []
        for parts in split_lines:
            if len(parts) == 1:
                expanded_lines.append(parts[0])
                continue

            expanded = ''
            for column_index, part in enumerate(parts[:-1]):
                expanded += part
                expanded += ' ' * (column_widths[column_index] - len(part) + 1)
            expanded += parts[-1]
            expanded_lines.append(expanded)

        return expanded_lines

    def expandTabsForPlainText(self, text):
        lines = text.split('\n')
        expanded_lines = []
        tabbed_block = []

        def flushTabbedBlock():
            if not tabbed_block:
                return None
            expanded_lines.extend(self.expandTabbedLinesForPlainText(tabbed_block))
            tabbed_block.clear()
            return None

        for line in lines:
            if '\t' in line:
                tabbed_block.append(line)
                continue

            flushTabbedBlock()
            expanded_lines.append(line)

        flushTabbedBlock()
        return '\n'.join(expanded_lines)

    def plainTextForClipboard(self, text_parts):
        return self.expandTabsForPlainText(''.join(text_parts))

    def setClipboardPlainText(self, text):
        self.clip.set_clipboard(text.encode('utf-16-le'), self.clip.UNITEXT)
        try:
            encoder = getattr(
                self.clip,
                'encode_text',
                lambda value: value.encode('cp1252'),
            )
            self.clip.set_clipboard(encoder(text), self.clip.TEXT)
        except (LookupError, UnicodeEncodeError):
            pass
    
    # convert a text selection to RTF
    # start to finish of selection
    def convertToRTF(self, start, finish, standard_hyperlinks=False):
        # get the text contents including images
        # tkinter proves "dump" for this
        if finish == 'end':
            finish = 'end-1c'
        initial_style_tags = [
            tag for tag in self.text.tag_names(start)
            if tag in self.style_tags
        ]
        initial_hyperlink_tags = [
            tag for tag in self.text.tag_names(start)
            if tag in self.hyperlink_tags
        ]
        textContents = self.text.dump(start, finish)

        body, font_ids, color_ids, has_formatting = self.convertDumpToRTFBody(
            textContents,
            initial_style_tags,
            initial_hyperlink_tags,
            standard_hyperlinks,
            attachment_references=bool(self.openFile) and start == '1.0' and finish == 'end-1c' and not standard_hyperlinks,
        )

        if has_formatting or color_ids or len(font_ids) > 1:
            data = self.buildRTFHeader(font_ids, color_ids) + body
        else:
            data = self.RTF_HEADER + body

        data = data.strip() # this is cleaner to remove extra whitespace
        data += '}'
        
        return data
    
    # save an RTF file that is open
    def writeCurrentDocument(self, show_confirmation=True):
        if self.openFile == '':
            messagebox.showerror(title='No open files to save', message='No open files to save')
            return False

        parent = (self.active_document.window if self.active_document is not None else None) or self.window
        self.syncOpenedAttachments()
        try:
            data = self.convertToRTF('1.0', 'end')
            atomic_write(self.openFile, data.encode('utf-8'))
        except (OSError, ValueError) as exc:
            messagebox.showerror('Error Saving Note', f'Could not save note: {exc}', parent=parent)
            return False
        try:
            self.search_index.update_file(self.openFile)
        except Exception as exc:
            self.LogWithDateTime('Search cache update failed:', exc)

        if self.active_document is not None:
            self.active_document.path = self.openFile
            self.active_document.content_hash = self.documentContentHash(data)
            self.active_document.dirty = False
            self.text.edit_modified(False)
            self.captureActiveDocumentState()
            self.updateDocumentTabTitle(self.active_document)
            self.synchronizeOpenDocumentCopies(
                self.active_document,
                data=data,
                dirty=False,
            )
        if show_confirmation:
            messagebox.showinfo(title='Saved file', message='Saved file', parent=parent)
        return True

    def saveRTF(self):
        return self.writeCurrentDocument(show_confirmation=True)

    def reloadCurrentDocument(self, event=None):
        """Replace every open copy of the active node with its saved contents."""
        document = self.active_document
        if document is None or not document.path:
            messagebox.showerror(
                'No open node to reload',
                'No open node to reload',
            )
            return 'break'

        self.captureActiveDocumentState()
        normalized_path = self.normalizedDocumentPath(document.path)
        copies = [
            candidate
            for candidate in self.open_documents.values()
            if self.normalizedDocumentPath(candidate.path) == normalized_path
        ]
        has_unsaved_changes = any(
            candidate.dirty or bool(candidate.text.edit_modified())
            for candidate in copies
        )
        if has_unsaved_changes and not messagebox.askyesno(
            'Discard changes?',
            f'Discard unsaved changes to {self.documentTabTitle(document).lstrip("* ")} '
            'and reload it from disk?',
        ):
            return 'break'

        try:
            try:
                with open(document.path, 'r', encoding='utf-8') as fi:
                    data = fi.read()
            except UnicodeDecodeError:
                with open(document.path, 'r') as fi:
                    data = fi.read()
            rt = RTFParser(data).parseme()
            self.validateRTFObjects(rt)
        except (OSError, RTFParseError) as exc:
            messagebox.showerror(
                'Error Reloading Node',
                f'Could not reload node file: {exc}',
            )
            return 'break'

        if not self.isSupportedRTF(rt):
            messagebox.showerror(
                'Error Reloading Node',
                'Unsupported RTF header',
            )
            return 'break'

        content_hash = self.documentContentHash(data)
        for copy in copies:
            self.replaceDocumentContent(copy, rt, content_hash, dirty=False)
        self.activateDocument(document, synchronize_current=False)
        document.text.focus_set()
        return 'break'

    def saveModifiedDocuments(self, documents=None):
        self.syncOpenedAttachments()
        original_document = self.active_document
        saved_count = 0
        try:
            for document in self.open_documents.values() if documents is None else documents:
                if not document.path or not document.text.edit_modified():
                    continue
                self.activateDocument(document, select_tab=False)
                if not self.writeCurrentDocument(show_confirmation=False):
                    return None
                saved_count += 1
        finally:
            if original_document is not None:
                self.activateDocument(original_document, select_tab=False)
        return saved_count

    def saveAllTabs(self, event=None):
        saved_count = self.saveModifiedDocuments()
        if saved_count:
            messagebox.showinfo('Saved files', f'Saved {saved_count} open note(s).')
        return 'break'

    def moveSelectedNodeBy(self, offset, event=None):
        """Move the selected note within its current sibling list and save it."""
        selection = self.tree.selection()
        node = selection[0] if selection else self.selected_node
        if not node:
            return 'break'

        self.cancelPendingNodePreview()
        parent = self.get_node_parent(node)
        siblings = list(self.tree.get_children(parent))
        try:
            old_index = siblings.index(node)
        except ValueError:
            return 'break'
        new_index = old_index + offset
        if new_index < 0 or new_index >= len(siblings):
            return 'break'

        self.tree.move(node, parent, new_index)
        if not self.persistSiblingOrder(parent):
            self.tree.move(node, parent, old_index)
        self.tree.selection_set(node)
        self.tree.focus(item=node)
        self.tree.see(node)
        self.selected_node = node
        self.invalidateOtherTrees()
        return 'break'

    def moveSelectedNodeUp(self, event=None):
        return self.moveSelectedNodeBy(-1, event)

    def moveSelectedNodeDown(self, event=None):
        return self.moveSelectedNodeBy(1, event)
    
    def createRootNode(self):
        """Create a node at the top level regardless of the current selection."""
        self.selectTreeView(self.all_notes_view)
        return self.createNewNode(parent_node='')

    def createNewNode(self, parent_node=None):
        """Create a node beneath the selected node or an explicit parent."""
        sel = self.selected_node if parent_node is None else parent_node
        if not sel:
            if self.active_tree_view.root_path:
                return None
            sel = ''

        new_node_index = len(self.tree.get_children(sel))
        while True:
            newNodeName = f'newNode{new_node_index}'
            path = self.resolveNodePath(
                os.path.join(self.get_node_path(sel), newNodeName)
            )
            if not os.path.exists(path) and not os.path.exists(path + '.rtf'):
                break
            new_node_index += 1

        file_path = path + '.rtf'
        
        # create the new dir to go with the new file
        os.makedirs(path, exist_ok=True)
        # create new RTF with basics, just the header
        with open(file_path, 'w') as fi:
            fi.write(self.RTF_HEADER + '}')
        
        new_node = self.tree.insert(
            sel,
            'end',
            text=newNodeName,
            values=('',),
        )
        self.persistSiblingOrder(sel)
        self.invalidateOtherTrees()
        return new_node

    def documentIsUnderNodePath(self, document_path, node_path):
        document_path = self.normalizedDocumentPath(document_path)
        node_path = self.normalizedDocumentPath(node_path)
        if document_path == self.normalizedDocumentPath(node_path + '.rtf'):
            return True
        try:
            return os.path.commonpath([node_path, document_path]) == node_path
        except ValueError:
            return False

    def closeDocumentsUnderNodePath(self, node_path, force=True):
        for document_id, document in list(self.open_documents.items()):
            if document.path and self.documentIsUnderNodePath(document.path, node_path):
                if not self.closeDocument(document_id, force=force):
                    return False
        return True

    def remapOpenDocumentPaths(self, old_node_path, new_node_path):
        old_node_path = os.path.abspath(os.path.normpath(old_node_path))
        new_node_path = os.path.abspath(os.path.normpath(new_node_path))
        normalized_old_node_path = self.normalizedDocumentPath(old_node_path)
        old_note_path = self.normalizedDocumentPath(old_node_path + '.rtf')
        old_relative = self.normalizeNoteOrderPath(os.path.relpath(old_node_path, self._node_root_path()))
        new_relative = self.normalizeNoteOrderPath(os.path.relpath(new_node_path, self._node_root_path()))
        self.wrap_preferences = {
            new_relative + key[len(old_relative):] if key == old_relative or key.startswith(old_relative + '/') else key: value
            for key, value in self.wrap_preferences.items()
        }
        if self.config_dict.has_section('document_wrapping'):
            self.config_dict.set(
                'document_wrapping', self.notebookPreferenceOption('documents'), json.dumps(self.wrap_preferences),
            )

        for document in list(self.open_documents.values()):
            if not document.path:
                continue
            normalized_path = self.normalizedDocumentPath(document.path)
            if normalized_path == old_note_path:
                new_document_path = new_node_path + '.rtf'
            else:
                try:
                    is_descendant = (
                        os.path.commonpath([normalized_old_node_path, normalized_path])
                        == normalized_old_node_path
                    )
                except ValueError:
                    is_descendant = False
                if not is_descendant:
                    continue
                new_document_path = os.path.join(
                    new_node_path,
                    os.path.relpath(document.path, old_node_path),
                )

            if document.window is None:
                self.unregisterOpenDocumentPath(document)
            document.path = os.path.normpath(new_document_path)
            relative_file = os.path.relpath(document.path, self._node_root_path())
            document.relative_path = os.path.splitext(relative_file)[0]
            if document.window is None:
                self.registerOpenDocumentPath(document)
            self.updateDocumentTabTitle(document)
            if document is self.active_document:
                self.openFile = document.path
    
    def archiveSelectedNode(self):
        node = self.selected_node
        if not node:
            return None

        relative_path = self.get_node_path(node)
        node_path = self.resolveNodePath(relative_path)
        if not messagebox.askyesno(
            'Archive notes?',
            f'Compress "{relative_path}" and all of its child notes into the archive?',
        ):
            return None

        # Closing affected editors gives each unsaved document its normal
        # save/discard/cancel prompt before any on-disk files are moved.
        if not self.closeDocumentsUnderNodePath(node_path, force=False):
            return None
        try:
            record = self.archive_store.archive(relative_path)
        except (ArchiveError, OSError, shutil.Error) as exc:
            messagebox.showerror('Archive failed', str(exc))
            return None

        # Keep descendant order metadata so restoring the archive also restores
        # the ordering within its subtree.
        self.removeNodeFromOrdering(relative_path, keep_descendants=True)
        self.refreshNodeTrees()
        messagebox.showinfo(
            'Notes archived',
            (
                f'Archived "{record.original_path}" and '
                f'{record.note_count} note(s) to the compressed archive.'
            ),
        )
        return 'break'

    def deleteNode(self):
        parent = self.selected_node
        if len(parent) == 0:
            return None

        relative_path = self.get_node_path(parent)
        path = self.resolveNodePath(relative_path)
        result = messagebox.askquestion('Delete', f'Are you sure you want to delete {self.tree.item(parent)["text"]}?')
        
        if result == 'yes':
            shutil.rmtree(path)
            os.remove(path + '.rtf')
            self.removeNodeFromOrdering(relative_path)
            self.closeDocumentsUnderNodePath(path)
            self.refreshNodeTrees()
        else:
            pass
    
    def renameFileAndDir(self, node, old_path, new_path):
        try:
            old_path_withnodedir = self.resolveNodePath(old_path)
            new_path_withnodedir = self.resolveNodePath(new_path)
            newpath = RenamePathToPath(old_path_withnodedir, new_path_withnodedir)
            if os.path.exists(newpath) or os.path.exists(newpath + '.rtf'):
                raise ValueError('A node with that name already exists')
        except (AssertionError, ValueError) as e:
            messagebox.showerror('Error Renaming Node', str(e) or 'Error Renaming Node')
            return None

        old_normalized = self.normalizeNoteOrderPath(old_path)
        requested_new_normalized = self.normalizeNoteOrderPath(
            os.path.relpath(newpath, self._node_root_path())
        )
        old_parent_path = old_normalized.rsplit('/', 1)[0] if '/' in old_normalized else ''
        requested_new_parent = (
            requested_new_normalized.rsplit('/', 1)[0]
            if '/' in requested_new_normalized
            else ''
        )
        old_sibling_names = self.noteNamesOnDisk(old_parent_path)
        new_sibling_names = (
            old_sibling_names
            if old_parent_path == requested_new_parent
            else self.noteNamesOnDisk(requested_new_parent)
        )

        shutil.move(old_path_withnodedir, newpath)
        shutil.move(old_path_withnodedir + '.rtf', newpath + '.rtf')
        self.remapOpenDocumentPaths(old_path_withnodedir, newpath)
        
        relative_newpath = os.path.relpath(newpath, self._node_root_path())

        self.remapNodeOrdering(
            old_path,
            relative_newpath,
            old_sibling_names,
            new_sibling_names,
        )

        old_root = self.normalizedDocumentPath(old_path_withnodedir)
        for view in self.tree_views.values():
            root = self.resolveNodePath(view.root_path)
            if view.root_path and os.path.commonpath([self.normalizedDocumentPath(root), old_root]) == old_root:
                suffix = os.path.relpath(root, old_path_withnodedir)
                view.root_path = os.path.normpath(os.path.join(relative_newpath, suffix))
                self.tree_tabs.tab(view.pane, text=self.treeViewTitle(view))
        self.refreshNodeTrees()
        self.selectNodePath(relative_newpath, open_document=False)

    def duplicateNode(self):
        """Copy the selected node subtree and prompt for the copy's name."""
        node = self.selected_node
        if not node:
            return None

        self.cancelMoveNode()
        self.cancelInlineRename()
        source_relative_path = self.get_node_path(node)
        source_path = self.resolveNodePath(source_relative_path)
        parent_relative_path = os.path.dirname(os.path.normpath(source_relative_path))
        if parent_relative_path == '.':
            parent_relative_path = ''

        source_name = self.tree.item(node)['text']
        duplicate_name = encode_filename(f'{source_name} copy')
        copy_number = 2
        while True:
            duplicate_relative_path = (
                os.path.join(parent_relative_path, duplicate_name)
                if parent_relative_path
                else duplicate_name
            )
            duplicate_path = self.resolveNodePath(duplicate_relative_path)
            if not os.path.exists(duplicate_path) and not os.path.exists(duplicate_path + '.rtf'):
                break
            duplicate_name = encode_filename(f'{source_name} copy {copy_number}')
            copy_number += 1

        try:
            shutil.copytree(source_path, duplicate_path)
            try:
                shutil.copy2(source_path + '.rtf', duplicate_path + '.rtf')
            except Exception:
                shutil.rmtree(duplicate_path)
                raise
        except (OSError, shutil.Error) as exc:
            messagebox.showerror('Error Duplicating Node', str(exc))
            return None

        siblings = self.noteNamesOnDisk(parent_relative_path)
        self.updateNoteOrdering(lambda: self.setParentNoteOrder(parent_relative_path, siblings))
        self.refreshNodeTrees()
        if not self.pathInTreeView(duplicate_relative_path):
            self.selectTreeView(self.all_notes_view)
        self.selectNodePath(duplicate_relative_path, open_document=False)
        self.renameNode()
        return 'break'

    def beginMoveNode(self):
        """Wait for the user to click the node that will become the new parent."""
        node = self.selected_node
        if not node:
            return None
        self.cancelInlineRename()
        self.move_source_node = node
        self.tree.widget.configure(cursor='crosshair')
        return 'break'

    def makeSelectedNodeRoot(self):
        """Move the selected node and its subtree to the top level."""
        node = self.selected_node
        if not node:
            return None
        if not os.path.dirname(self.get_node_path(node)):
            return 'break'

        self.cancelMoveNode()
        self.cancelInlineRename()
        old_path = self.get_node_path(node)
        new_path = self.nodeDiskName(node)
        self.renameFileAndDir(node, old_path, new_path)
        return 'break'

    def cancelMoveNode(self):
        if self.move_source_node is None:
            return None
        self.move_source_node = None
        self.tree.widget.configure(cursor='')
        return 'break'

    def cancelNodeInteraction(self, event=None):
        if self.format_painter_style is not None:
            return self.cancelFormatPainter(event)
        if self.move_source_node is not None:
            return self.cancelMoveNode()
        if self.rename_entry is not None:
            self.cancelInlineRename()
            return 'break'
        return None

    def completeMoveNode(self, event):
        source = self.move_source_node
        if source is None:
            return None

        destination = self.tree.identify('item', event.x, event.y)
        if not destination:
            return 'break'

        pointer = destination
        while pointer:
            if pointer == source:
                messagebox.showerror('Error Moving Node', 'A node cannot be moved inside itself.')
                return 'break'
            pointer = self.get_node_parent(pointer)

        old_path = self.get_node_path(source)
        new_path = os.path.join(
            self.get_node_path(destination),
            self.nodeDiskName(source),
        )
        self.cancelMoveNode()
        if os.path.normcase(os.path.normpath(new_path)) == os.path.normcase(os.path.normpath(old_path)):
            return 'break'
        self.renameFileAndDir(source, old_path, new_path)
        return 'break'
    
    def killUIPopup(self):
        if self.UI_popup is None:
            return
        self.UI_popup.destroy()
        self.UI_popup = None
    
    def cancelInlineRename(self):
        if self.rename_entry is not None:
            self.rename_entry.destroy()
            self.rename_entry = None

    def finishInlineRename(self, node, old_path):
        if self.rename_entry is None:
            return None
        new_name = self.rename_entry.get().strip()
        self.cancelInlineRename()
        if not new_name or new_name in ('.', '..'):
            messagebox.showerror('Error Renaming Node', 'Enter a non-empty node name.')
            return None
        new_name = encode_filename(new_name)
        parent_path = os.path.dirname(os.path.normpath(old_path))
        if parent_path == '.':
            parent_path = ''
        new_path = os.path.join(parent_path, new_name) if parent_path else new_name
        if os.path.normcase(os.path.normpath(new_path)) == os.path.normcase(os.path.normpath(old_path)):
            return None
        self.renameFileAndDir(node, old_path, new_path)

    def renameNode(self):
        node = self.selected_node
        if not node:
            return None
        self.cancelMoveNode()
        self.cancelInlineRename()
        node_path = self.get_node_path(node)
        bbox = self.tree.bbox(node, '#0')
        if not bbox:
            self.tree.widget.see(node)
            self.window.update_idletasks()
            bbox = self.tree.bbox(node, '#0')
        if not bbox:
            return None

        x, y, width, height = bbox
        entry = ttk.Entry(self.tree.widget, font=self.tkinter_font)
        entry.insert(0, self.tree.item(node)['text'])
        entry.select_range(0, 'end')
        entry.place(x=x, y=y, width=max(width, 100), height=height)
        self.rename_entry = entry
        entry.bind('<Return>', lambda _: self.finishInlineRename(node, node_path))
        entry.bind('<Escape>', lambda _: self.cancelInlineRename())
        entry.bind('<FocusOut>', lambda _: self.finishInlineRename(node, node_path))
        entry.focus_set()
        return 'break'
    
    def replaceTextSelectionForPaste(self):
        """Remove the selected content and place the cursor at its start."""
        if not self.text.tag_ranges('sel'):
            return

        paste_index = self.text.index('sel.first')
        self.text.delete('sel.first', 'sel.last')
        self.text.mark_set('insert', paste_index)

    def pasteFromClipboard(self, event=None):
        self.clip.open_clipboard()
        try:
            clip_rtf_data = self.clip.get_clipboard()
            get_file_paths = getattr(self.clip, 'get_file_paths', lambda: [])
            clipboard_files = get_file_paths() if clip_rtf_data is None else []
        finally:
            self.clip.close_clipboard()
        
        if clip_rtf_data == None: # fallback on grabbing very normal images from clipboard
            if clipboard_files:
                self.replaceTextSelectionForPaste()
                for path in clipboard_files:
                    try:
                        with Image.open(path) as opened_image:
                            self.createEmbeddedImage('insert', opened_image)
                    except (OSError, ValueError):
                        try:
                            with open(path, 'rb') as source:
                                self.createEmbeddedFile('insert', os.path.basename(path), source.read())
                        except OSError as exc:
                            messagebox.showerror('Could not paste attachment', str(exc))
                return 'break'

            clipimg = ImageGrab.grabclipboard()
            #print(clipimg)
            if clipimg == None: # if no image on clipboard, ignore
                return None
            
            if type(clipimg) == list:
                self.replaceTextSelectionForPaste()
                for path in clipimg:
                    try:
                        with Image.open(path) as opened_image:
                            self.createEmbeddedImage('insert', opened_image)
                    except (OSError, ValueError):
                        with open(path, 'rb') as source:
                            self.createEmbeddedFile('insert', os.path.basename(path), source.read())
                
                return 'break'
            
            self.replaceTextSelectionForPaste()
            self.createEmbeddedImage('insert', clipimg)
        else: # rtf data on the clipboard
            # parse it and display it as normal, to facilitate being able to copy-paste within SuperText
            try:
                parsed_clip = RTFParser(clip_rtf_data).parseme()
                self.validateRTFObjects(parsed_clip)
            except RTFParseError as exc:
                messagebox.showerror('Could not paste rich text', str(exc))
                return 'break'
            self.replaceTextSelectionForPaste()
            paste_mark = '__paste_insert'
            self.text.mark_set(paste_mark, 'insert')
            self.text.mark_gravity(paste_mark, 'right')
            try:
                self.displayNestedRTFStructure(parsed_clip, paste_mark)
            finally:
                self.text.mark_unset(paste_mark)
            #print(parsed_clip)
        return 'break'

    def copyFromClipboard(self, event=None):
        if not self.text.tag_ranges('sel'):
            return None
        start, end = self.text.index('sel.first'), self.text.index('sel.last')
        dumped = self.text.dump(start, end)
        text_parts = self.dumpTextWithoutAlignmentPadding(dumped)
        windows = [value for kind, value, _ in dumped if kind == 'window']
        images = [value for kind, value, _ in dumped if kind == 'image']
        plain = self.plainTextForClipboard(text_parts)
        # Prepare payloads before taking the OS clipboard lock. Reading a
        # missing attachment must not leave that lock held or erase a cut.
        rtf = self.convertToRTF(start, end, standard_hyperlinks=True).encode('utf-8') if text_parts or windows else None
        if windows and not plain:
            plain = '\n'.join(
                self.text.boxes.boxes[name]['editor'].get('1.0', 'end-1c')
                if name in self.text.boxes.boxes else self.embedded_files[name]['filename']
                if name in self.embedded_files else '----'
                for name in windows)
        self.clip.open_clipboard()
        try:
            self.clip.clear_clipboard()
            if rtf is not None:
                self.setClipboardPlainText(plain)
                self.clip.set_clipboard(rtf, self.clip.RTF_NO_OBJ)
                if (any(value in self.hyperlink_tags for kind, value, _ in dumped
                        if kind in {'tagon', 'tagoff'})
                        or any(tag in self.hyperlink_tags for tag in self.text.tag_names(start))):
                    html_format = self.clip.register_format('HTML Format')
                    if html_format is not None:
                        self.clip.set_clipboard(self.clipboardHTMLPayload(self.selectionAsHTML(dumped, start)), html_format)
            elif images:
                photo = self.getPhotoImageForEmbeddedImage(images[0])
                if photo is not None:
                    output = io.BytesIO()
                    ImageTk.getimage(photo).save(output, 'DIB')
                    self.clip.set_clipboard(output.getvalue(), self.clip.BITMAP)
        finally:
            self.clip.close_clipboard()
        return 'break'

    def cutTextSelection(self, event=None):
        """Copy the selected rich content and remove it from the document."""
        if not self.text.tag_ranges('sel'):
            return None

        sel_start = self.text.index('sel.first')
        sel_end = self.text.index('sel.last')
        self.copyFromClipboard(event)
        self.text.delete(sel_start, sel_end)
        self.scheduleToolbarStyleUpdate()
        self.scheduleCenteredTextLayoutRefresh()
        self.scheduleTableLayoutRefresh()
        return 'break'
    
    # find the node with the path specified
    def find_self(self, file):
        if not file:
            return ''
        scope_parent = os.path.dirname(self.active_tree_view.root_path)
        path = os.path.relpath(file, scope_parent) if scope_parent else file
        parent = ''
        for segment in path.split(os.sep):
            children = {self.nodeDiskName(node): node for node in self.tree.get_children(parent)}
            parent = children.get(segment)
            if parent is None:
                return ''
        return parent
    
    # get the parent of a node in a node tree
    # node->node
    def get_node_parent(self, node):
        return self.tree.parent(node)
    
    # get the full file path of the node from the node itself
    def nodeDiskName(self, node):
        item = self.tree.item(node)
        values = item.get('values', ())
        return str(values[0]) if values and values[0] else item['text']

    def get_node_path(self, node):
        if len(node) == 0:
            return ''
        basepath = self.nodeDiskName(node)
        while (node := self.get_node_parent(node)) != '':
            upper_node = self.nodeDiskName(node)
            basepath = upper_node + os.sep + basepath
        
        return os.path.join(os.path.dirname(self.active_tree_view.root_path), basepath)

    def populateNodeTree(self, startPath='', currentNode=None):
        """Load two levels so collapsed nodes have the right disclosure arrows."""
        def insert(parent, name):
            return self.tree.insert(parent, 'end', text=decode_filename(name), values=(name,))

        parent = currentNode or ''
        root_path = self.active_tree_view.root_path
        self.tree.delete(*self.tree.get_children(parent))
        if not parent and root_path:
            if os.path.isfile(self.resolveNodePath(root_path) + '.rtf'):
                branch = insert('', os.path.basename(root_path))
                self.populateNodeTree(self.resolveNodePath(root_path), branch)
                self.tree.item(branch, open=True)
        else:
            parent_path = os.path.relpath(startPath, self._node_root_path()) if startPath else ''
            if parent_path == '.':
                parent_path = ''
            for name in self.noteNamesOnDisk(parent_path):
                node = insert(parent, name)
                for child in self.noteNamesOnDisk(os.path.join(parent_path, name)):
                    insert(node, child)

        if not parent and self.tree.get_children():
            self.selected_node = self.tree.get_children()[0]
            self.tree.selection_set(self.selected_node)
            self.tree.focus(item=self.selected_node)
        elif not parent:
            self.selected_node = ''

    def invalidateOtherTrees(self):
        for view in self.tree_views.values():
            if view is not self.active_tree_view:
                view.needs_refresh = True

    def refreshNodeTrees(self):
        self.invalidateOtherTrees()
        self.refreshCurrentTree()

    def refreshCurrentTree(self):
        self.cancelPendingNodePreview()
        self.cancelInlineRename()
        self.cancelMoveNode()
        selection = self.tree.selection()
        selected_path = self.get_node_path(selection[0]) if selection else ''

        def expanded_paths(parent):
            for node in self.tree.get_children(parent):
                if self.tree.item(node, 'open'):
                    yield self.get_node_path(node)
                    yield from expanded_paths(node)

        paths = list(expanded_paths(''))
        self.populateNodeTree()
        for path in paths:
            if not self.pathInTreeView(path) or not os.path.isfile(self.resolveNodePath(path) + '.rtf'):
                continue
            node = self.find_self(path)
            if node and not self.tree.item(node, 'open'):
                self.populateNodeTree(self.resolveNodePath(path), node)
                self.tree.item(node, open=True)
        if selected_path and self.selectNodePath(selected_path, open_document=False) is None:
            document = self.open_documents.get(self.editor_tabs.select())
            if document is not None and document.path:
                self.selectNodePath(document.relative_path, open_document=False)
        self.active_tree_view.needs_refresh = False
        self.treeOpenClose(None)

if __name__ == '__main__':
    dev_version_number = 1.16
    print(f"SuperText Version {dev_version_number}")
    RTFWindow()
