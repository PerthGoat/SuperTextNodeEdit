# SuperTextNodeEdit development guide

SuperText 1.17 is a Tk desktop notebook. A note is an RTF file paired with a
directory. Keep both together for backups and use disposable notebooks for
experiments. The editor understands a subset of RTF and can lose unsupported
content on a round trip.

Read this before editing. Follow [AGENTS.md](AGENTS.md), verify the affected
behavior, and update the relevant sections before handoff. Keep this file under
20,000 characters including whitespace. Preserve compact UI spacing.

## Run and check

Start at the repository root. Use Python 3.10+ syntax, a Python build with
Tkinter, and Pillow. Substitute the chosen interpreter for `python`
(for example, `py -3.13` on Windows).

```powershell
python -m pip install Pillow
python __main__.py
python -B -m unittest discover -s unittests -p "test*.py"
```

- Launching the app uses the **working directory** for `rtfjournal.ini` and
  relative `nodeDir` values. A missing INI gets `BASE_CONFIG_CONST` with
  `[constants]`, `RTF_HEADER`, and `nodeDir=nodes/`. Treat existing INI and
  notebook files as user data. For isolated manual UI work run
  `python unittests/ui_audit_demo.py`. It rewrites its sample notes and
  config under ignored `unittests/artifacts/audit-desktop/`.
- `make test` runs discovery with `python3`. `make all` uses `rm` and `zip` to
  rebuild ignored `SuperText.pyz` from `__main__.py`, `LICENSE`, and `src/`.
  Run with `python SuperText.pyz` in an environment with Tk and Pillow. An
  existing archive may predate source changes. Optional static check with
  Pyright installed in the chosen environment is `python -m pyright`.

### Focused tests

Append module names or `module.Class.test_method` to
`python -B -m unittest -v`. Prefix each module below with `unittests.`.

| Area | Test modules |
| --- | --- |
| RTF grammar, escapes, malformed input, seeded fuzz | `test_rtfparser`, `test_rtf_fuzz` |
| Paths, cache, ZIP lifecycle | `test_helperfunctions`, `test_search_index`, `test_archive_store` |
| Platform menus, bindings, mocked macOS clipboard | `test_platform_ui`, `test_os_specific` |
| Tree, tabs, note windows, formatting, undo, clipboard, tables | `test_app_functionality` |
| Attachments, failed saves, filenames, boxes, find, columns, resource cleanup | `test_audit_features` |
| Window layout and nonblank capture | `test_visual_smoke` |

The first three rows run without a Tk display. The GUI classes probe Tk in a
subprocess and may skip. Screen capture can skip separately. Its output is
`unittests/artifacts/visual/main_window.png`. Check skip counts before reporting
UI coverage. `unittests/benchmark_attachments.py` measures loading time and
peak allocations with a 16 MiB payload outside discovery.

Use `TestRTFWindowFunctionality.setUp` as the integration fixture. Tests load
`__main__.py` by file path, patch the app's `Clipboard`, and pass a temporary
INI with an absolute notebook path to `RTFWindow(configFile=...,
start_mainloop=False, start_worker=False)`. Drain `processActionQueueItem()`
explicitly when needed. The fixture enables its scratch editor for low-level
tests. A real pathless placeholder and its ribbon must stay disabled.

## Where state lives

Most behavior is in `RTFWindow` in [__main__.py](__main__.py). Look up the
symbols below before changing a workflow. `src/uicomponents.py` holds widget
wrappers and the responsive `FormattingRibbon`.

- **Tree views.** `createTreeView` adds a `NodeTreeView` for All Notes or a
  focused subtree. Each owns a pane, tree, ribbon, note tabs and a
  `documents_by_path` lookup. Properties such as `tree` and `editor_tabs` follow
  the active view. `refreshNodeTrees` refreshes the current view and marks
  others stale. Focused trees last for the session.
- **Documents.** `open_documents` is keyed by editor widget ID and includes
  standalone windows. Many editors can share a path. `OpenDocument` owns the
  editor, style and link tables, image references, embedded objects, typing
  style, dirty/loading flags, content hash and custom undo stacks. If adding
  state mirrored on the controller, check `captureActiveDocumentState`,
  `activateDocument`, `resetDocumentState` and `clearDocumentResources` together.
- **Navigation.** Press and release on the same row schedules a 400 ms
  preview in the first tab. Arrow keys also preview there. Double-click
  cancels the pending preview and forces a separate tab. Replacing a dirty
  preview prompts first. `openNoteInNewWindow` reuses one window per note.
- **Multiple copies.** Despite the README's independent-edits wording,
  `snapshotOpenDocument` can open unsaved content. Switching away or saving
  calls `synchronizeOpenDocumentCopies` across matching normalized paths.
  Matching hashes only need dirty-state updates. Changed copies go through
  `replaceDocumentContent`, which resets their undo history. Reload checks
  all copies for unsaved changes and replaces all after successful parsing.
- **Tk event loop.** `start_worker` controls queue draining on the Tk thread
  via `after_idle` then `after` every 50 ms. Search threads capture their
  stores and post `PrioritizedItem` callbacks. Keep Tk calls on the UI thread.
  `queueNotebookAction` checks `notebook_generation`. Search and archive dialogs
  have separate generation guards against stale results. Cancel pending
  preview and layout callbacks when replacing or destroying their targets.

## Notebook and file operations

- For `Work/Plan`, `relative_path` omits the extension, `path` names the
  absolute `Work/Plan.rtf`, and `Work/Plan/` holds children and companion
  files. `resolveNodePath` checks normalized containment. Use
  `normalizedDocumentPath` for editor identity. `src/helperfunctions.py`
  encodes special or reserved components with `~st~` and percent escapes.
  Display decoded labels but use `nodeDiskName`, `get_node_path` and the
  tree item's stored value for disk operations.
- `noteNamesOnDisk` scans files only. Read `tree.item(node, 'values')` in
  `nodeDiskName`, since the full item converts numeric names such as `001`
  to integers. `populateNodeTree` loads two levels for disclosure arrows.
  `selectNodePath` materializes missing branches for links and search hits.
  Recheck a missing name on disk before replacing its siblings or a stale
  selection can collapse unrelated branches after a rename.
- `onTreeSelectionChanged` only updates selection. Call `resizeTreeColumn`
  on structural changes, including programmatic expansion. Measuring every
  visible row during ordinary selection slows navigation on large trees.
- `openNotebook` checks access, syncs attachments and offers save/discard/cancel
  before resetting views. `chooseDefaultNotebook` separately persists the
  startup path. `setActiveNotebook` switches search, archive and preferences.
  Keep INI interpolation disabled. `notebookPreferenceOption` retains plain
  keys for the original notebook and adds a path hash for others. JSON in
  `[note_order]` maps slash-separated parents to ordered disk names. New
  siblings follow in casefolded order. `[document_wrapping]` stores per-note
  booleans shared by open copies. `[symbol_picker]` keeps 12 recent symbols.
  `writeConfig` uses `atomic_write`. `saveNotebookPreference` restores the
  previous INI value on failure so later writes cannot commit a failed
  sibling reorder or wrap toggle.
- Rename and move share `renameFileAndDir`. Check both destinations and
  descendants, then follow `remapOpenDocumentPaths`, wrap preferences,
  `remapNodeOrdering` and focused tree roots. `src/helperfunctions.move_note`
  uses two same-filesystem renames for rename, move, archive and restore.
  A failed folder rename attempts to roll the RTF back. Update open paths
  only after both succeed. `duplicateNode` copies the on-disk subtree.
  `deleteNode` removes both parts after confirmation and force-closes affected
  editors. Archiving gives affected editors normal save prompts first.
- `src/archive_store.py` writes the complete subtree to a versioned ZIP in
  `.supertext-archive/`, verifies it and stages removal. Preserve descendant
  ordering for restore. Abort on unreadable directories. A failed archive
  rollback retains the staged file and verified ZIP. Restore rejects either existing destination, checks
  member paths in staging and removes the ZIP after moving both parts back.

## RTF and saving

1. `tryReadShowRTF` reads a snapshot or `readNoteFile` (UTF-8 with a default
   encoding fallback). `parseNoteForOpening` parses and validates custom
   objects before replacing editor contents. `isSupportedRTF` requires leading
   `rtf1`, `ansi`, a root `pard` and a `fonttbl` group. Rich paste validates
   embedded data before deleting the selection.
2. `src/RTFParser.py` implements the subset described by `src/rtf_subset.ebnf`.
   `parseme()` returns nested lists of tuples. Commands are `RTFCMD`, root text
   is `TEXT` and nested text is `CMDPARAM`. Preserve one whitespace delimiter
   consumed per command, escaped literals, full-codepoint `\uN?` escapes and
   signed UTF-16 pairs. One root group, depth limit 200, only whitespace
   allowed afterward. Malformed input raises `RTFParseError`.
3. `displayNestedRTFStructure` builds font and color tables and recurses with
   a copy of each group's style. Multiple font families work despite the
   README limitation. `convertToRTF` uses Tk `dump` and `convertDumpToRTFBody`.
   Exclude Tk's terminal newline and alignment padding. Seed style and link
   tags active at the range start, deduplicate boundary events and close
   adjacent links before opening the next. Test selections starting inside
   a tag and exactly at its boundary.
4. `writeCurrentDocument` syncs external attachments, serializes UTF-8 and
   calls `src/attachments.atomic_write` (same-directory temp, flush, fsync,
   replace). Preserve the previous file and dirty flag on failure. Cache
   updates are best effort after the write. Save then updates the content
   hash, clears modified state and synchronizes open copies.

### Embedded objects and clipboard

- Keep rendering, validation, serialization, plain-text search and clipboard
  behavior aligned when changing a destination. Images use PNG hex in
  `pict` and need live Tk references. Embedded windows include `supertexthr`
  rules, `supertextascii` boxes (hex UTF-8 JSON) and `supertextfile` attachments.
  `src/ascii_boxes.py` anchors a separate editable text widget and schedules
  margin layout. `supertextlink` stores hex type and target with a visible
  `supertextdisplay` group.
- `showInsertHyperlinkDialog` scans paths once on the first node choice.
  Use widget-owned radio commands here. A StringVar trace capturing its
  own variable kept dialogs and their path lists alive after close. Keep
  selection colors above foreground, highlight and link tags.
- `Attachment.rtf_data` keeps small payloads inline as `supertextdata`. Full
  note serialization can migrate lazy inline data at **1 MiB or larger** to
  `<note>/.attachments/<sha256>.bin` via `supertextfileref`. References resolve
  through the owning document path. A missing blob must fail save. Retain
  unused blobs for older copies. `syncOpenedAttachments` checks even inactive
  documents, retries unstable external saves and marks changes dirty. Polling
  runs every second and saving or closing also checks for changes.
- `copyFromClipboard` exports rich selections with inline payloads and
  standard RTF fields for links. Omit `fldinst` when displaying or indexing.
  Build payloads before locking the clipboard and release it in `finally`.
  `src/os_specific.py` dispatches to Win32 ctypes or macOS AppKit via JXA.
  Linux rich clipboard integration is incomplete. Use `bindShortcut` and
  `bindContextMenu` for platform modifiers and macOS Control-click.

## Search paths

- `src/document_find.py` searches live Tk widgets from `documentSearchTargets`,
  including unsaved edits and box text. Find highlights are transient.
- `src/search_index.py` searches saved RTF. `NoteSearchIndex.refresh` tracks
  relative file paths, mtime_ns and size in rebuildable
  `.supertext-search.sqlite3`. A read error leaves the signature pending for
  retry. Malformed RTF is indexed as empty until its signature changes.
  `iter_note_files` also supplies the link picker and skips archive and
  attachment storage. If text extraction changes, rebuild the cache for
  testing because existing signatures can still match.
- Hashed casefolded 1–3 character grams select candidates. Re-read each
  candidate through `rtf_to_plain_text` and apply the limit **after** exact
  substring verification. Preserve original snippet offsets when casefolding
  expands characters. Active indexing excludes the archive directory.
  `NoteArchiveStore.search` scans ZIPs separately for paths and visible text.
  Archived results open read-only previews.

## UI regression checks

- Keep the Nodes caption as a separate fixed label in `ScrollableTreeView`.
  Only the tree column should scroll sideways. Set row height from the font's
  linespace plus 4 pixels to avoid clipped descenders. Allow
  `FormattingRibbon.arrange_groups` to wrap on narrow windows. Hide the
  horizontal editor scrollbar while word wrap is on.
- `undoDocument` and `redoDocument` interleave Tk edits with per-document
  formatting runs and horizontal rule history using `formattingHistoryDigest`.
  Preserve `ScrollableText.delete` hooks for rule removal. Test mixed styles,
  intervening typing, save then undo, and switching tabs. `ColumnEditor`
  block edits should pad short lines and undo as one operation.
- In `src/column_edit.py`, `ColumnEditor.destroy` unbinds each class binding
  and deletes its Tcl command only if still registered. Python 3.15 Tkinter
  removes the command in `unbind_class` while earlier versions need explicit
  cleanup. Double deletion interrupts tab and root destruction and can leave
  later tests using a stale Tk root. Check both widget destruction and
  callback release in `test_closed_tabs_release_column_editor_callbacks`.
- Tables use pipe and tab text with measured tab stops. `refreshTableLayout`
  must account for mixed fonts and embedded objects. Keep separator rows
  out of TSV/HTML exports. Test repeated layout and reload for stale tags,
  widgets, cursor state and callbacks.

## Last verified on Windows · 2026-12-19

Full discovery passed all 231 tests on Python 3.13.9, Tk 8.6.15 and
Pillow 13.0.0. Used a temporary Python copy with its matching cached Tcl/Tk
package because the VM's installed Tk DLLs failed to load. The five helper
tests also passed with `-O`. Compileall passed. Pyright 1.1.414 with
`--pythonpath` pointing at that interpreter reported zero errors and warnings
for the default, 3.10 and 3.15 targets.

Desktop checks used a disposable notebook. Verified distinct `001` and `1`
notes, a note named `Results.rtf`, expansion through a sibling rename,
URL/file/node link modes, saved and reloaded navigation, selected link
contrast, wrap toggle and archive/restore. A 12-dialog stress check
retained zero closed hyperlink dialogs. Earlier 221-test builds passed on
Tk 9 with Python 3.14 and 3.15. Packaging and native macOS/Linux behavior
were not tested in this audit.
