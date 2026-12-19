"""Regression coverage for storage, editor features, and resource lifetimes."""
import configparser
import gc
import json
import os
from pathlib import Path
import random
from types import SimpleNamespace
import unittest
from typing import Any
from unittest import mock
import weakref

import unittests.test_app_functionality as fixtures
from src.attachments import LARGE_ATTACHMENT
from src.helperfunctions import encode_filename, decode_filename
from src.search_index import rtf_to_plain_text


class FilenameTests(unittest.TestCase):
    def test_portable_names_round_trip_without_collisions(self):
        names = ['plain name', 'budget: 50% / Q?', 'CON', 'Lpt1.txt', 'trailing.',
                 'trailing ', '~st~CON', 'a\\b', 'café ☃', 'quote"*<>|', '..']
        encoded = [encode_filename(name) for name in names]
        self.assertEqual(len(set(encoded)), len(names))
        for original, safe in zip(names, encoded):
            self.assertEqual(original, decode_filename(safe))
            self.assertFalse(set(safe) & set('<>:"/\\|?*'))
            self.assertFalse(safe.endswith(('.', ' ')))
        self.assertEqual('legacy%20name', decode_filename('legacy%20name'))


@unittest.skipUnless(fixtures.can_create_tk(), 'Tk display unavailable')
class EditorAuditTests(unittest.TestCase):
    window: Any
    node_dir: Path

    setUp = fixtures.TestRTFWindowFunctionality.setUp
    cleanup_window = fixtures.TestRTFWindowFunctionality.cleanup_window
    write_node = fixtures.TestRTFWindowFunctionality.write_node

    def open_note(self, name='alpha', body='Hello world'):
        self.write_node(name, body)
        self.window.populateNodeTree()
        self.window.selectNodePath(name)
        return self.window.active_document

    def test_large_attachment_is_lazy_and_survives_rename_and_archive(self):
        document = self.open_note()
        payload = b'large payload\0' * (LARGE_ATTACHMENT // 10)
        name = self.window.createEmbeddedFile('end-1c', 'big?.bin', payload)
        self.assertTrue(self.window.writeCurrentDocument(False))
        self.assertLess(Path(document.path).stat().st_size, 2000)
        self.assertIsNone(self.window.embedded_files[name].payload)
        with mock.patch.object(Path, 'read_bytes', side_effect=AssertionError('eager payload read')):
            self.window.reloadCurrentDocument()
        attachment = next(iter(self.window.embedded_files.values()))
        self.assertEqual(payload, attachment['data'])
        self.window.renameFileAndDir(self.window.selected_node, 'alpha', 'renamed')
        self.assertEqual(payload, attachment['data'])
        record = self.window.archive_store.archive('renamed')
        self.window.archive_store.restore(record.archive_id)
        self.assertEqual(payload, attachment['data'])

    def test_legacy_inline_attachment_stays_lazy_until_used_or_saved(self):
        payload = b'z' * LARGE_ATTACHMENT
        body = r'{\*\supertextfile {\supertextfilename 6269672e62696e}{\supertextdata ' + payload.hex() + '}}'
        document = self.open_note(body=body)
        attachment = next(iter(self.window.embedded_files.values()))
        self.assertIsNone(attachment.payload)
        self.assertIsNotNone(attachment.hex_data)
        self.assertTrue(self.window.writeCurrentDocument(False))
        self.assertLess(Path(document.path).stat().st_size, 2000)
        self.assertEqual(payload, attachment['data'])

    def test_external_save_updates_inactive_note_and_persists(self):
        document = self.open_note()
        name = self.window.createEmbeddedFile('end-1c', 'edit?.txt', b'original')
        with mock.patch.object(self.window, 'openWithDefaultApplication'):
            self.window.openEmbeddedFile(name)
        attachment = document.embedded_files[name]
        path = Path(attachment['opened_path'])
        self.assertNotIn('?', path.name)
        self.open_note('beta')
        path.write_bytes(b'edited externally and saved')
        self.window.syncOpenedAttachments()
        self.assertTrue(document.dirty)
        self.assertEqual(b'edited externally and saved', attachment['data'])
        self.window.activateDocument(document)
        self.assertTrue(self.window.writeCurrentDocument(False))
        self.window.reloadCurrentDocument()
        self.assertEqual(b'edited externally and saved', next(iter(self.window.embedded_files.values()))['data'])

    def test_failed_atomic_save_keeps_previous_note(self):
        document = self.open_note()
        previous = Path(document.path).read_bytes()
        document.text.insert('end-1c', 'unsaved changes')
        with mock.patch('src.attachments.os.replace', side_effect=OSError('disk full')), mock.patch.object(fixtures.app.messagebox, 'showerror'):
            self.assertFalse(self.window.writeCurrentDocument(False))
        self.assertEqual(previous, Path(document.path).read_bytes())

    def test_missing_blob_does_not_silently_remove_attachment_on_save(self):
        document = self.open_note()
        name = self.window.createEmbeddedFile('end-1c', 'big.bin', b'x' * LARGE_ATTACHMENT)
        self.window.writeCurrentDocument(False)
        previous = Path(document.path).read_bytes()
        document.embedded_files[name].blob_path().unlink()
        with mock.patch.object(fixtures.app.messagebox, 'showerror'):
            self.assertFalse(self.window.writeCurrentDocument(False))
        self.assertEqual(previous, Path(document.path).read_bytes())

    def test_special_node_name_remains_readable_after_reload_and_duplicate(self):
        self.open_note()
        display = 'Plan: Q1 / Q2? café'
        entry = mock.Mock()
        entry.get.return_value = display
        self.window.rename_entry = entry
        self.window.finishInlineRename(self.window.selected_node, 'alpha')
        encoded = encode_filename(display)
        self.assertTrue((self.node_dir / (encoded + '.rtf')).is_file())
        self.assertEqual(display, self.window.tree.item(self.window.selected_node)['text'])
        self.assertEqual(encoded, self.window.get_node_path(self.window.selected_node))
        self.window.populateNodeTree()
        self.assertIsNotNone(self.window.selectNodePath(encoded))
        self.assertIn(display, self.window.documentTabTitle(self.window.active_document))
        with mock.patch.object(self.window, 'renameNode'):
            self.window.duplicateNode()
        self.assertEqual(display + ' copy', self.window.tree.item(self.window.selected_node)['text'])

    def test_wrap_preference_persists_per_note_and_follows_rename(self):
        alpha = self.open_note()
        self.window.setDocumentTextWrapping(alpha, False)
        beta = self.open_note('beta')
        self.assertTrue(beta.wrap_text)
        self.window.activateDocument(alpha)
        self.window.selected_node = self.window.find_self('alpha')
        self.window.renameFileAndDir(self.window.selected_node, 'alpha', 'renamed')
        config = json.loads(self.window.config_dict.get('document_wrapping', 'documents'))
        self.assertIs(False, config['renamed'])
        self.assertNotIn('alpha', config)
        self.window.closeDocumentTab(alpha.tab_id, force=True)
        self.window.selectNodePath('renamed')
        self.assertFalse(self.window.active_document.wrap_text)

    def test_find_searches_unsaved_text_and_editable_box_text(self):
        self.open_note(body='one Alpha two alpha')
        self.window.text.insert('end-1c', ' ALPHA')
        self.window.text.boxes.create('end-1c', 'alpha inside box')
        self.window.showDocumentFind()
        finder = self.window.document_find
        finder.query.set('alpha')
        finder.refresh()
        self.assertEqual(4, len(finder.matches))
        self.assertEqual('1 of 4 matches', finder.status.get())
        finder.step(-1)
        self.assertEqual('4 of 4 matches', finder.status.get())
        finder.match_case.set(True)
        finder.refresh()
        self.assertEqual(2, len(finder.matches))
        finder.query.set('not present')
        finder.refresh()
        self.assertEqual('No matches', finder.status.get())
        finder.close()
        self.assertFalse(self.window.text.tag_ranges('find_all'))
        self.assertEqual([], finder.matches)
        self.assertEqual([], finder.query.trace_info())

    def test_ascii_box_dialog_cannot_edit_a_reused_preview_tab(self):
        first = self.open_note()
        self.write_node('beta', 'Other note')
        self.window.populateNodeTree()
        self.window.showAsciiBoxDialog()
        dialog = self.window.window.winfo_children()[-1]
        self.window.previewNodeInFirstTab(self.window.find_self('beta'))
        self.assertIs(first, self.window.active_document)
        frame, = dialog.winfo_children()
        next(button for button in frame.winfo_children() if button.winfo_class() == 'TButton').invoke()
        self.assertFalse(dialog.winfo_exists())
        self.assertEqual({}, self.window.text.boxes.boxes)
        self.assertFalse(first.text.edit_modified())

    def test_range_formatting_keeps_mixed_styles_in_compact_history(self):
        self.open_note(body='a' * 4000)
        app = self.window
        app.applyStylePropertyToRange('1.1000', '1.3000', 'highlight', '#ffff00')
        with mock.patch.object(app, 'getTextStyleAt', wraps=app.getTextStyleAt) as style_at:
            app.applyStylePropertyToRange('1.500', '1.3500', 'bold', True)
        self.assertLessEqual(style_at.call_count, 6)
        entry = app.active_document.formatting_undo_stack[-1]
        self.assertEqual(32, len(entry.text_digest))
        self.assertEqual(3, len(entry.after))
        self.assertTrue(app.getTextStyleAt('1.1000')['bold'])
        self.assertEqual('#ffff00', app.getTextStyleAt('1.1000')['highlight'])
        app.undoDocument()
        self.assertFalse(app.getTextStyleAt('1.1000')['bold'])
        self.assertEqual('#ffff00', app.getTextStyleAt('1.1000')['highlight'])
        app.undoDocument()
        self.assertFalse(app.text.edit_modified())
        self.assertFalse(app.active_document.dirty)

    def test_ascii_box_edits_round_trip_and_notebook_search_uses_content(self):
        self.open_note()
        name = self.window.text.boxes.create('1.0', 'Editable text', 20, 4, 'right')
        box = self.window.text.boxes.boxes[name]
        box['editor'].insert('end-1c', ' ☃')
        rtf = self.window.convertToRTF('1.0', 'end')
        self.assertIn('Editable text ☃', rtf_to_plain_text(rtf))
        self.window.writeCurrentDocument(False)
        self.window.reloadCurrentDocument()
        self.assertEqual(1, len(self.window.text.boxes.boxes))
        loaded = next(iter(self.window.text.boxes.boxes.values()))
        self.assertEqual('Editable text ☃', loaded['editor'].get('1.0', 'end-1c'))
        self.assertEqual('right', loaded['side'])

    def test_repeated_reload_releases_old_widgets_and_tags(self):
        self.open_note()
        for _ in range(3):
            self.window.createEmbeddedFile('end-1c', 'test.bin', b'payload')
            self.window.text.boxes.create('end-1c', 'box')
            self.window.text.edit_modified(False)
            self.window.active_document.dirty = False
            self.window.reloadCurrentDocument()
        self.window.window.update_idletasks()
        self.assertEqual([], self.window.text.widget.winfo_children())
        self.assertFalse(any(tag.startswith('ascii_box_') for tag in self.window.text.tag_names()))

    def test_closed_tabs_release_column_editor_callbacks(self):
        self.open_note()
        app = self.window
        refs = []
        for _ in range(5):
            tab = app.createDocumentTab()
            refs.append(weakref.ref(tab.text.columns))
            commands = tuple(tab.text.columns.commands.values())
            app.closeDocument(tab.tab_id, force=True)
            self.assertFalse(tab.text.winfo_exists())
            for command in commands:
                self.assertFalse(app.window.tk.call('info', 'commands', command))
            del tab
        app.window.update()
        gc.collect()
        self.assertTrue(all(ref() is None for ref in refs))

    def test_link_dialog_releases_widgets_and_only_walks_on_node_choice(self):
        self.open_note()
        app = self.window
        app.text.tag_add('sel', '1.0', '1.5')
        refs = []
        with mock.patch.object(app, 'availableNodePaths', return_value=['alpha']) as paths:
            for _ in range(4):
                dialog = app.showInsertHyperlinkDialog()
                refs.append(weakref.ref(dialog))
                app.killUIPopup()
                del dialog
            paths.assert_not_called()
            dialog = app.showInsertHyperlinkDialog()
            buttons = {button.cget('value'): button for frame in dialog.winfo_children()
                       for button in frame.winfo_children() if button.winfo_class() == 'TRadiobutton'}
            for kind in ('node', 'url', 'node'):
                buttons[kind].invoke()
            paths.assert_called_once()
            dialog.destroy()
        self.assertIsNone(app.UI_popup)
        gc.collect()
        self.assertTrue(all(ref() is None for ref in refs))

    def test_leading_zero_name_opens_the_correct_file_and_keeps_distinct_order(self):
        self.write_node('1', 'Other note')
        document = self.open_note('001', 'Leading zeros')
        self.assertEqual('001', document.relative_path)
        self.assertEqual('Leading zeros', document.text.get('1.0', 'end-1c'))
        self.window.moveSelectedNodeDown()
        self.assertEqual(['1', '001'], self.window.loadNoteOrdering()[''])
        document.text.insert('end-1c', ' edited')
        self.assertTrue(self.window.writeCurrentDocument(False))
        self.assertEqual('Other note', rtf_to_plain_text((self.node_dir / '1.rtf').read_text()))

    def test_selection_does_not_remeasure_tree_and_only_files_become_nodes(self):
        app = self.window
        self.write_node('short', 'Text')
        (self.node_dir / 'report.rtf').mkdir()
        (self.node_dir / 'report.rtf.rtf').write_text(app.RTF_HEADER + 'Report}')
        app.populateNodeTree()
        app.window.update()
        self.assertEqual(['report.rtf', 'short'], app.noteNamesOnDisk(''))
        with mock.patch.object(app, 'resizeTreeColumn') as resize:
            for node in app.tree.get_children():
                app.tree.selection_set(node)
                app.window.update()
                self.assertEqual(node, app.selected_node)
            resize.assert_not_called()

    def test_failed_folder_rename_rolls_back_file_and_open_document(self):
        document = self.open_note()
        child = self.write_node(Path('alpha') / 'child', 'Nested')
        original = Path(document.path)
        rename = os.rename

        def locked_folder(source, destination):
            if Path(source).is_dir():
                raise PermissionError('folder locked')
            rename(source, destination)

        with mock.patch('os.rename', side_effect=locked_folder), \
                mock.patch.object(fixtures.app.messagebox, 'showerror') as error:
            self.window.renameFileAndDir(self.window.selected_node, 'alpha', 'renamed')
        error.assert_called_once()
        self.assertTrue(child.is_file())
        self.assertTrue(original.is_file())
        self.assertFalse((self.node_dir / 'renamed.rtf').exists())
        self.assertEqual(original, Path(document.path))
        self.assertEqual('alpha', self.window.get_node_path(self.window.selected_node))

    def test_rename_keeps_unrelated_branches_expanded(self):
        self.write_node('001', 'Notes')
        self.write_node(Path('001') / 'child', 'Detail')
        app = self.window
        self.open_note('1', 'Different note')
        app.selectNodePath(os.path.join('001', 'child'), open_document=False)
        app.selectNodePath('1', open_document=False)
        app.renameFileAndDir(app.selected_node, '1', 'Survey 1')
        self.assertTrue(app.tree.item(app.find_self('001'), 'open'))
        self.assertEqual('Survey 1', app.get_node_path(app.selected_node))

    def test_failed_preference_writes_do_not_leak_into_next_config_save(self):
        self.write_node('beta', 'Beta')
        document = self.open_note()
        app = self.window
        with mock.patch.object(app, 'writeConfig', side_effect=OSError('disk full')), \
                mock.patch.object(fixtures.app.messagebox, 'showerror') as error:
            app.moveSelectedNodeDown()
            app.setDocumentTextWrapping(document, False)
        self.assertEqual(2, error.call_count)
        self.assertTrue(document.wrap_text)
        self.assertTrue(app.wrap_text_var.get())
        self.assertEqual({}, app.loadNoteOrdering())
        app.rememberSpecialCharacter('!')
        config = configparser.ConfigParser(interpolation=None)
        config.read(app.configFile, encoding='utf-8')
        self.assertFalse(config.has_option('note_order', 'parents'))
        self.assertFalse(config.has_option('document_wrapping', 'documents'))

    def test_replacing_links_does_not_accumulate_tcl_commands(self):
        self.open_note()
        app = self.window
        app.window.update()
        before = set(app.window.tk.call('info', 'commands'))
        for i in range(20):
            app.applyHyperlinkToRange('1.0', '1.5', 'node', f'target{i}')
        app.text.tag_add('sel', '1.0', '1.5')
        tags = app.text.tag_names('1.0')
        self.assertGreater(tags.index('sel'), tags.index(app.hyperlinkTagAt('1.0')))
        app.removeHyperlinksFromRange('1.0', '1.5')
        self.assertFalse(set(app.window.tk.call('info', 'commands')) - before)

    def test_sparse_layout_skips_unformatted_lines(self):
        self.open_note(body=r'{\qc Heading}')
        app = self.window
        app.text.insert('end-1c', '\n' + 'ordinary prose\n' * 500 + 'one\ttwo\n\nthree\tfour', ())
        app.window.update()
        with mock.patch.object(app, 'getTextStyleAt', wraps=app.getTextStyleAt) as style, \
                mock.patch.object(app, 'lineHasTableCells', wraps=app.lineHasTableCells) as table:
            app.refreshCenteredTextLayout()
            app.refreshTableLayout()
        self.assertLess(style.call_count, 10)
        self.assertLess(table.call_count, 10)
        self.assertEqual({1}, app.centeredLines())
        for line in (502, 504):
            self.assertTrue(any(app.isTableTag(tag) for tag in app.text.tag_names(f'{line}.0')))

    def test_seeded_editor_round_trips_preserve_whitespace_and_unicode(self):
        self.open_note(body='')
        app = self.window
        rng = random.Random(3304)
        for case in range(100):
            expected = ''.join(rng.choices('ab Z{}\\\n\té☃😀', k=rng.randrange(70))) + ' ' * (case % 4)
            app.text.delete('1.0', 'end')
            app.text.insert('1.0', expected)
            with self.subTest(case=case):
                self.assertEqual(expected, rtf_to_plain_text(app.convertToRTF('1.0', 'end')))
        expected = app.text.get('1.0', 'end-1c')
        self.assertTrue(expected.endswith('   '))
        self.assertTrue(app.writeCurrentDocument(False))
        app.reloadCurrentDocument()
        self.assertEqual(expected, app.text.get('1.0', 'end-1c'))

    def test_failed_file_paste_keeps_selection_for_both_clipboard_sources(self):
        self.open_note()
        app = self.window
        missing = [str(self.node_dir / 'missing.bin')]
        app.text.tag_add('sel', '1.0', '1.5')
        for paths in (missing, []):
            with mock.patch.object(app.clip, 'get_file_paths', return_value=paths), \
                    mock.patch.object(fixtures.app.ImageGrab, 'grabclipboard', return_value=missing), \
                    mock.patch.object(fixtures.app.messagebox, 'showerror') as error:
                self.assertEqual('break', app.pasteFromClipboard())
                error.assert_called_once()
            self.assertEqual('Hello', app.text.get('sel.first', 'sel.last'))
            self.assertFalse(app.text.edit_modified())

    def test_oversized_format_controls_do_not_break_note_open(self):
        digits = '9' * 5000
        body = r'{\colortbl ;\red255\blue0;;}' + ''.join(
            '\\' + prefix + digits + ' ' for prefix in ('f', 'fs', 'cf', 'highlight'))
        self.open_note(body=body + 'readable')
        self.assertEqual('readable', self.window.text.get('1.0', 'end-1c'))
        self.assertEqual({0: None, 1: '#ff0000', 2: None}, self.window.color_table)

    def test_invalid_embedded_object_does_not_replace_current_document(self):
        document = self.open_note()
        before = self.window.text.get('1.0', 'end-1c')
        Path(document.path).write_text(self.window.RTF_HEADER + r'{\*\supertextascii 00}}', encoding='utf-8')
        with mock.patch.object(fixtures.app.messagebox, 'showerror') as error:
            self.window.reloadCurrentDocument()
        error.assert_called_once()
        self.assertEqual(before, self.window.text.get('1.0', 'end-1c'))

    def test_copy_box_without_surrounding_text_preserves_its_content(self):
        self.open_note(body='')
        self.window.text.boxes.create('1.0', 'copy this box')
        self.window.text.tag_add('sel', '1.0', '1.1')
        self.window.copyFromClipboard()
        rich = next(data for data, kind in self.window.clip.set_calls if kind == self.window.clip.RTF_NO_OBJ)
        self.assertIn('copy this box', rtf_to_plain_text(rich.decode('utf-8')))

    def test_column_insert_pads_short_rows_and_undo_is_one_action(self):
        self.open_note(body=r'abcd{\par }x{\par }wxyz')
        columns = self.window.text.columns
        columns.rectangle = (1, 3, 3, 3)
        columns.replace('!')
        self.assertEqual('abc!d\nx  !\nwxy!z', self.window.text.get('1.0', 'end-1c'))
        self.window.text.edit_undo()
        self.assertEqual('abcd\nx\nwxyz', self.window.text.get('1.0', 'end-1c'))

    def test_column_replace_multiline_and_backspace_do_not_join_rows(self):
        self.open_note(body=r'abcd{\par }efgh{\par }ijkl')
        columns = self.window.text.columns
        columns.rectangle = (1, 1, 3, 3)
        self.assertEqual('bc\nfg\njk', columns.selected_text())
        columns.replace('X\nY\nZ')
        self.assertEqual('aXd\neYh\niZl', self.window.text.get('1.0', 'end-1c'))
        columns.replace('', erase='back')
        self.assertEqual('ad\neh\nil', self.window.text.get('1.0', 'end-1c'))
        columns.rectangle = (1, 0, 3, 0)
        columns.replace('', erase='back')
        self.assertEqual('ad\neh\nil', self.window.text.get('1.0', 'end-1c'))


if __name__ == '__main__':
    unittest.main()
