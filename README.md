# SuperTextNodeEdit
An epic text editor written in pure Python + Tkinter, saving via the rich text format.

# Warning:
```This project is still early in development and may have bugs causing data loss, loss of compatibility with old files, and new compatability issues with rich text editors. Back up your RTF files please! I use SuperText as a daily driver for note taking at work but I'm aware it may have and has had unexpected shortcomings.```

## What does this offer?
The design is loosely inspired by MemPad (https://www.horstmuc.de/wmem.htm) and CherryTree.

However, there was one huge limitation with MemPad: it does not support images, or any rich text formatting for that matter. For me, for a note-taking app, that's a killer feature, 
especially when it comes to a node-based editor like this. In addition, MemPad is Windows only.. which sucks for everyone else.

CherryTree supports a lot more in terms of images, rich text, etc, but relies on storing documents in formats that would be tricky for people to figure out, or tricky to open in platform built-in rich text editors.

## Format
I designed this to store its contents in a way that would be friendly towards encryption systems that worked on a per-file basis, because I use this with a per-file encryption container that I use on Google drive for my notes.
Each node consists of a .RTF file and a folder, and the contents of each node are the RTFs in that folder, and their folders as well.

## Why rich text?
The .rtf format might seem odd for a project like this, being that it was designed by Microsoft. I specifically chose it so that it would provide a format that is easy to send to
your coworkers or your boss if they needed a copy of one of your notes from your notebook. In addition, every rich text editor that I know of, including WordPad.exe on Windows PCs
that do not have Microsoft Word, is able to open and display a RTF file. Also a lot of newer formats are a lot more complex than RTF, and I'm making this as a hobby project.

## Cross-platform
SuperText runs on Windows and macOS with Python 3, Tk, and Pillow. On macOS it
uses the native AppKit pasteboard (through the built-in JavaScript for
Automation runtime), so no PyObjC package is required. Rich text, plain text,
HTML tables, images, and Finder file copies are exchanged in their native
macOS clipboard formats. Linux can run the editor, but its rich clipboard
integration is not implemented yet.

Keyboard shortcuts use **Ctrl** on Windows/Linux and **Command** on macOS.
Right-click menus also support the standard macOS **Control-click** gesture.

## Opening notebooks

A notebook is a directory containing SuperText notes. Use **File → Open
Notebook...** to choose a directory and replace the current tree and tabs.
SuperText prompts to save any open edits before switching. **File → Set
Default Notebook...** saves the directory to open at startup. Use **File →
Open Default Notebook** to switch to that directory during a session.

## Creating notes

Use **Nodes → Add Root Node** to create a note at the top level of the node
tree, even when another note is selected. Use **Nodes → Add Child** or
right-click a note and choose **Add Child** to create a note beneath it.
To move an existing note and all of its children to the top level, select it
and use **Nodes → Make Root Node**, or choose **Make Root Node** from its
right-click menu.

## Ordering notes

Select a note and use **Nodes → Move Up** or **Nodes → Move Down** to
change its position among notes under the same parent. The same commands are
available by right-clicking a note. You can also press **Alt+Up/Down** on
Windows and Linux, or **Option+Up/Down** on macOS.

Manual order is saved per notebook and parent in `rtfjournal.ini` under
the optional `[note_order]` section. Notes that have not been ordered yet are
shown alphabetically, so older config files continue to work without a
migration.

## Searching notes
Use **Edit → Find in Document** or **Ctrl+F** (**Command+F** on macOS) to
search the current document, including unsaved edits and text inside ASCII
boxes. Matches are highlighted; **F3 / Shift+F3** or **Next / Previous** cycle
through them. The find window also offers a case-sensitive option.

Use **Edit → Search All Notes** or press **Ctrl+Shift+F** (**Command+Shift+F**
on macOS) to search for a
case-insensitive substring across every saved note. Double-click a result to
open it, including notes in tree branches that have not been expanded yet.
Enable **Include archived notes** to search compressed bundles as well.
Opening an archived result shows the full note text in a read-only preview.

Search uses an incremental SQLite n-gram index, so unchanged RTF files are not
reparsed on every search. The hidden `.supertext-search.sqlite3` file beside the
notes is only a rebuildable cache: it stores paths, file signatures, and hashed
n-grams rather than a second plaintext copy of note contents.

## Hyperlinks

Highlight text and choose **Insert → Hyperlink...** or press **Ctrl+K**
(**Command+K** on macOS). A link
can open another node in the current notebook, a website or other registered
URL, or a file URL. Hyperlinks are saved with the note and preserved by rich
text copy and paste. Copies also include standard RTF and HTML links so the
hyperlinks remain clickable when pasted into compatible document software.
Right-click a hyperlink to copy its destination or edit the link.

## Special characters

Choose **Insert → Special Character...** to open a character picker. Symbols
are grouped into categories including checkmarks, arrows, mathematical and
currency symbols, Latin-1, and extended ASCII (CP437). Select a character and
choose **Insert**, or double-click it, to add it at the text cursor.
The **Recent symbols** row shows up to 12 distinct symbols you last inserted,
newest first. It stays available when you change categories or restart SuperText.

## Horizontal lines

Choose **Insert → Horizontal Line** to add a divider at the text cursor. The
divider is placed on its own line, spans the full usable document width, and
automatically resizes with the editor. Horizontal lines are preserved when a
note is saved and reopened.

## Lists and checklists

Use **Bullets** or **Checklist** in the ribbon, or choose the corresponding
command from **Insert**. The command applies to the current line or all
selected lines. Use the same command again to remove those list markers.

Press **Enter** to add another item, or press **Enter** on an empty item to
end the list. Click a checkbox to check or uncheck it, or press **Ctrl+Enter**
(**Command+Enter** on macOS) on its line. The list markers and checkbox states
are saved with the note and preserved when you copy the list text.

## Formatting notes

The ribbon above a note offers font family, size, bold, italic, underline,
center alignment, and text color. Select text to format it, or choose a font,
size, emphasis, or color at the cursor to format what you type next. The ribbon
is available in tabs and in notes opened in their own windows.

Use **Highlight → Choose Color…** in the ribbon to add a background color to
selected text or to text you type next. **Highlight → No Highlight** removes
that background color while keeping the text color. These commands are also
available in the **Format** menu. Highlights are saved with the note.

Choose **Format → Underline** or press **Ctrl+U** (**Command+U** on macOS) to
toggle underlining for selected text, or for text typed at the cursor.

Place the text cursor in formatted text and choose **Format → Format Painter**
or press **Ctrl+Shift+C** (**Command+Shift+C** on macOS). The next text you
highlight receives the same font, size, text color, highlight color, bold,
italic, underline, and alignment styling. The painter switches off after one
use. Press **Escape** to cancel it before applying the style.

Tables can be copied in interoperable formats by right-clicking anywhere in a
table and choosing **Copy Table as TSV** or **Copy Table as HTML**. Header
separator rows are omitted; the HTML option also provides a formatted table to
applications that accept HTML clipboard content. The same menu can add a row
below the clicked row, add a column to the right of the clicked cell, or
reformat damaged tab- or pipe-delimited rows back into the normal table
structure.

## Archiving notes

Select a note and use **Nodes → Archive** (or right-click it and choose
**Archive**) to compress that note and its complete child subtree. Archives are
stored as ZIP bundles in the hidden `.supertext-archive` folder inside the
notebook directory; the active copies are removed only after the new bundle
passes an integrity check.

Use **Nodes → Browse Archive...** to list or search the visible text and names
of notes inside the compressed bundles. Double-click a result or choose
**Open Note** to preview its text. Choose **Restore Bundle** to return the
archived subtree to its original location.
Restore refuses to overwrite an active note at the same path.

## Working with tabs

Right-click a node and choose **Open Tree in New Tab** to focus on that node and
its descendants. The tree tabs run across the top of the window, and each one
keeps its own set of open note tabs. Switch back to **All Notes** to browse the
full notebook. To close a focused tree, right-click its top tab and choose
**Close Tree Tab**. SuperText prompts about unsaved edits in that tree.
Tree tabs belong to the current notebook session.

Choose **Open in New Window** from the **Nodes** menu or by right-clicking a
note or tab. The window shows a single editable note. Use **Save** or
**Ctrl+S** (**Command+S** on macOS) to save it. Opening the same note again
brings its existing window forward.

Double-clicking a note opens it in an editor tab, so several notes can remain
open at the same time. A single click previews the note in the first (leftmost)
tab without creating another tab. Selecting notes with the tree's arrow keys
uses the same preview tab; the remaining tabs stay pinned to their notes. Every
double-click creates a separate tab, even when that note is already open. Each
tab keeps its own unsaved edits and undo history.

Use **Ctrl+W** and **Ctrl+Shift+S** (or **Command+W** and **Command+Shift+S** on
macOS) to close the current tab and save all modified tabs. Tabs can also be
closed from their right-click menu (or with the middle mouse button on
Windows/Linux). A leading `*` on a tab means that it has unsaved changes.

Use **File → Reload from Disk** or press **Ctrl+R** (**Command+R** on macOS)
to discard unsaved changes to the current note and read its saved contents
again. The same command is available by right-clicking a tab. SuperText asks
for confirmation when the note has unsaved changes.

## Document wrapping and column editing

**View → Wrap Text** or **Alt+Z** (**Option+Z** on macOS) changes only the
current note. The preference is saved per note in `rtfjournal.ini`, follows
renames and moves, and is shared by tabs showing that note. Unwrapped notes
have a horizontal scrollbar.

**Alt-drag** (**Option-drag** on macOS) selects a rectangle. Drag vertically
without changing the column to create multiple cursors, then type on all
selected lines at once. Short lines are padded when inserting past their ends.
Typing, Backspace, Delete, copy, cut, paste, and undo work with the block.
**Escape** or a normal click returns to ordinary selection. **View → Column
Editing** also enables rectangular selection with ordinary dragging. For
predictable columns across long lines, turn wrapping off first.

## ASCII text boxes

Choose **Insert → ASCII Text Box...**, enter text, dimensions, and a left or
right position, then choose **Insert**. Click inside the ASCII border to edit
its text directly; its content wraps and scrolls within the chosen height.
Press **Escape** to return focus to the document. The box stays anchored to
its paragraph while page text flows beside it and resumes the full width
below it. Boxes, their text, and their dimensions survive saving and reopening
and participate in both document and notebook search.

## Attachments and portable filenames

Double-click an attachment to open it in its associated application. While
the note remains open, external saves are imported about once a second and
mark that note as modified, even in an inactive tab. Save the note normally
to persist the updated attachment. Saving or closing a tab also checks for
external updates immediately.

Attachments of at least **1 MiB** are stored as content-addressed binary files
under `<note>/.attachments/`, with a small reference in the RTF. This keeps
opening notes independent of attachment size. Older inline attachments are
read lazily and migrate on the next save; smaller attachments remain inline.
Keep the companion note folder with the RTF when copying or backing up notes.
Node duplication, moving, renaming, archiving, and restoring include this
folder. Rich clipboard copies include the actual payload for portability.
Unused companion blobs are retained to avoid invalidating other open copies
or older backups of an RTF.

New node names and exported attachment filenames encode special characters
with UTF-8 percent encoding and a `~st~` prefix, including Windows reserved
names and path separators. The tree, tabs, and attachment labels show the
readable original names. Existing ordinary filenames remain compatible.

## What is required to run this?
You can run this as long as you have Python 3 with Tk and Pillow. Pillow is used because it makes it very easy to convert images to the TK format, grab the clipboard, and ensure that the images in the document are
consitent in their formatting. I like them to all be PNG because I like PNG.

## Tests
Run the full unit test suite with:
```shell
python3 -m unittest discover -s unittests -p "test*.py"
```

The suite covers parser behavior, helper functions, core node/file workflows, RTF text conversion, Tk layout checks, and a visual screenshot smoke test. The screenshot test saves artifacts under `unittests/artifacts/visual/` when the active desktop allows screen capture; it skips cleanly in headless or restricted environments.

The suite includes seeded fuzz tests for RTF parsing, Unicode escapes, embedded
boxes, editor round trips, and indexed search. Run the focused checks with

```shell
python3 -m unittest unittests.test_rtf_fuzz unittests.test_audit_features unittests.test_search_index
```

For static checks, activate a Python environment with Pillow and Pyright,
then run `python -m pyright` from the project directory. If Pyright detects a
different interpreter, pass `--pythonpath` followed by the path to the
environment's Python executable. Select that interpreter in VS Code for Pylance.

## Limitations?
Currently, this program can only handle a limited subset of RTF. This may never change. This means that if someone modified one of your docs and sent it back to you, there's
no guarantee it would work in this program.

In addition, the rich text is currently limited to 1 font per the document. This will probably change in the future as the program gets more fleshed out with more components.
