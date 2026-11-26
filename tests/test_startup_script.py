"""Startup script execution and compact inline editor dialog tests."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from multi_script_editor.core.settings_model import SettingsModel
from multi_script_editor.scriptEditor import scriptEditorClass
from multi_script_editor.vendor.Qt.QtCore import Qt, QTimer
from multi_script_editor.vendor.Qt.QtWidgets import QApplication, QComboBox, QDialog, QLineEdit, QMessageBox, QPushButton


class StartupScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _cleanup_editor(self, editor):
        if editor is None:
            return
        for index in range(editor.tab.count()):
            editor.tab.widget(index).edit.document().setModified(False)
        editor.close()
        editor.saveSession = lambda *args, **kwargs: None
        editor.deleteLater()
        self.app.processEvents()

    def test_inline_startup_script_runs_without_echo_or_execution_record(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = SettingsModel(settings_dir=folder)
            data = settings.read_settings()
            code = "startup_marker = 'ok'\nprint('startup output')"
            data.update(
                echo_executed_code=True,
                record_execution_time=True,
                startup_script_enabled=True,
                startup_script_mode='inline',
                startup_script_code=code,
            )
            settings.write_settings(data)

            editor = None
            try:
                editor = scriptEditorClass(settings_dir=folder)
                editor.show()
                for _ in range(3):
                    self.app.processEvents()

                self.assertEqual(editor.namespace.get('startup_marker'), 'ok')
                output_text = editor.out.toPlainText()
                self.assertIn('startup output', output_text)
                self.assertNotIn("startup_marker = 'ok'", output_text)
                self.assertNotIn("print('startup output')", output_text)
                self.assertEqual(editor.out.executions, [])
                self.assertEqual(editor.output_navigation.selector.count(), 0)
                self.assertFalse(editor.output_navigation.start_button.isEnabled())

                editor.execute_command_requested.emit("print('manual run')", False)
                self.app.processEvents()
                self.assertEqual(len(editor.out.executions), 1)
                self.assertEqual(editor.output_navigation.selector.count(), 1)
                self.assertIn("print('manual run')", editor.out.toPlainText())
                self.assertIn('manual run', editor.out.toPlainText())
            finally:
                editor.namespace.pop('startup_marker', None)
                self._cleanup_editor(editor)

    def test_file_startup_script_runs_without_echo_or_execution_record(self):
        with tempfile.TemporaryDirectory() as folder:
            script_file = Path(folder) / 'startup_hook.py'
            script_file.write_text(
                "file_startup_marker = 42\nprint('file startup ran')\n",
                encoding='utf-8',
            )
            settings = SettingsModel(settings_dir=folder)
            data = settings.read_settings()
            data.update(
                echo_executed_code=True,
                record_execution_time=True,
                startup_script_enabled=True,
                startup_script_mode='file',
                startup_script_path=str(script_file),
            )
            settings.write_settings(data)

            editor = None
            try:
                editor = scriptEditorClass(settings_dir=folder)
                editor.show()
                for _ in range(3):
                    self.app.processEvents()

                self.assertEqual(editor.namespace.get('file_startup_marker'), 42)
                output_text = editor.out.toPlainText()
                self.assertIn('file startup ran', output_text)
                self.assertNotIn('file_startup_marker = 42', output_text)
                self.assertEqual(editor.out.executions, [])
                self.assertEqual(editor.output_navigation.selector.count(), 0)
            finally:
                editor.namespace.pop('file_startup_marker', None)
                self._cleanup_editor(editor)

    def test_configure_startup_script_uses_compact_isolated_editor_and_saves(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = SettingsModel(settings_dir=folder)
            data = settings.read_settings()
            data.update(
                maximized=True,
                always_ontop=True,
                startup_script_enabled=True,
                startup_script_mode='inline',
                startup_script_code="startup_runs = globals().get('startup_runs', 0) + 1",
            )
            settings.write_settings(data)

            editor = None
            qt_errors = []
            try:
                editor = scriptEditorClass(settings_dir=folder)
                editor.show()
                for _ in range(3):
                    self.app.processEvents()

                self.assertEqual(editor.namespace.get('startup_runs'), 1)
                expected_main = editor.namespace['self_main']
                expected_out = editor.namespace['self_output']
                settings_before = Path(settings.path).read_bytes()

                observed = {}

                def interact_and_accept():
                    dialogs = [d for d in editor.findChildren(QDialog) if d.isVisible()]
                    if not dialogs:
                        QTimer.singleShot(10, interact_and_accept)
                        return
                    dialog = dialogs[-1]
                    inline_editor = dialog._startup_script_editor
                    observed['isinstance'] = isinstance(inline_editor, scriptEditorClass)
                    observed['compact'] = inline_editor.compact
                    observed['isolated'] = inline_editor._isolated
                    observed['is_window'] = bool(inline_editor.windowFlags() & Qt.Window)
                    observed['is_maximized'] = inline_editor.isMaximized()
                    observed['menubar_visible'] = inline_editor.menubar.isVisible()
                    observed['tabbar_visible'] = inline_editor.tab.tabBar().isVisible()
                    observed['out_visible'] = inline_editor.out.isVisible()
                    observed['tab_count'] = inline_editor.tab.count()
                    observed['initial_text'] = inline_editor.tab.current().toPlainText()
                    observed['code_font_size'] = inline_editor.tab.current().font().pointSize()
                    observed['ui_font_size'] = dialog.font().pointSize()
                    observed['enabled_in_inline'] = inline_editor.isEnabled()

                    combo = dialog.findChild(QComboBox)
                    combo.setCurrentIndex(0)
                    self.app.processEvents()
                    observed['inline_visible_in_file'] = dialog._startup_script_inline_section.isVisible()
                    observed['file_visible_in_file'] = dialog._startup_script_file_section.isVisible()
                    observed['file_label'] = dialog._startup_script_file_label.text()
                    combo.setCurrentIndex(1)
                    self.app.processEvents()
                    observed['inline_visible_in_inline'] = dialog._startup_script_inline_section.isVisible()
                    observed['file_visible_in_inline'] = dialog._startup_script_file_section.isVisible()
                    observed['label_back_in_inline'] = dialog._startup_script_editor_label.text()
                    observed['text_back_in_inline'] = inline_editor.tab.current().toPlainText()

                    inline_editor.tab.current().setPlainText("updated_var = 'saved'")
                    observed['settings_unchanged_while_open'] = (
                        Path(settings.path).read_bytes() == settings_before
                    )
                    save_btn = next(
                        btn for btn in dialog.findChildren(QPushButton)
                        if btn.text() == 'Save'
                    )
                    save_btn.click()

                with patch('sys.excepthook', side_effect=lambda *args: qt_errors.append(args)):
                    QTimer.singleShot(0, interact_and_accept)
                    editor.configureStartupScript()
                    self.app.processEvents()

                self.assertEqual(qt_errors, [])
                self.assertTrue(observed['isinstance'])
                self.assertTrue(observed['compact'])
                self.assertTrue(observed['isolated'])
                self.assertFalse(observed['is_window'])
                self.assertFalse(observed['is_maximized'])
                self.assertFalse(observed['menubar_visible'])
                self.assertFalse(observed['tabbar_visible'])
                self.assertFalse(observed['out_visible'])
                self.assertEqual(observed['tab_count'], 1)
                self.assertEqual(
                    observed['initial_text'],
                    "startup_runs = globals().get('startup_runs', 0) + 1",
                )
                self.assertEqual(
                    observed['code_font_size'],
                    editor.tab.current().font().pointSize(),
                )
                self.assertTrue(observed['enabled_in_inline'])
                self.assertFalse(observed['inline_visible_in_file'])
                self.assertTrue(observed['file_visible_in_file'])
                self.assertEqual(observed['file_label'], 'File script:')
                self.assertTrue(observed['inline_visible_in_inline'])
                self.assertFalse(observed['file_visible_in_inline'])
                self.assertEqual(observed['label_back_in_inline'], 'Inline script:')
                self.assertEqual(
                    observed['text_back_in_inline'],
                    "startup_runs = globals().get('startup_runs', 0) + 1",
                )
                self.assertTrue(observed['settings_unchanged_while_open'])

                # Opening the dialog must not re-run startup code or clobber host namespace
                self.assertEqual(editor.namespace.get('startup_runs'), 1)
                self.assertIs(editor.namespace['self_main'], expected_main)
                self.assertIs(editor.namespace['self_output'], expected_out)
                self.assertEqual(
                    editor._current_settings['startup_script_code'],
                    "updated_var = 'saved'",
                )
                saved = SettingsModel(settings_dir=folder).read_settings_from_disk()
                self.assertEqual(saved['startup_script_code'], "updated_var = 'saved'")
            finally:
                editor.namespace.pop('startup_runs', None)
                self._cleanup_editor(editor)

    def test_configure_startup_script_cancel_discards_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = SettingsModel(settings_dir=folder)
            data = settings.read_settings()
            data.update(
                startup_script_enabled=True,
                startup_script_mode='inline',
                startup_script_code="original = True",
            )
            settings.write_settings(data)

            editor = None
            qt_errors = []
            try:
                editor = scriptEditorClass(settings_dir=folder)
                editor.show()
                for _ in range(3):
                    self.app.processEvents()

                expected_main = editor.namespace['self_main']
                expected_out = editor.namespace['self_output']

                def edit_and_cancel():
                    dialogs = [d for d in editor.findChildren(QDialog) if d.isVisible()]
                    if not dialogs:
                        QTimer.singleShot(10, edit_and_cancel)
                        return
                    dialog = dialogs[-1]
                    dialog._startup_script_editor.tab.current().setPlainText("discarded = True")
                    cancel_btn = next(
                        btn for btn in dialog.findChildren(QPushButton)
                        if btn.text() == 'Cancel'
                    )
                    cancel_btn.click()

                with patch('sys.excepthook', side_effect=lambda *args: qt_errors.append(args)):
                    QTimer.singleShot(0, edit_and_cancel)
                    editor.configureStartupScript()
                    self.app.processEvents()

                self.assertEqual(qt_errors, [])
                self.assertEqual(editor._current_settings['startup_script_code'], 'original = True')
                self.assertIs(editor.namespace['self_main'], expected_main)
                self.assertIs(editor.namespace['self_output'], expected_out)
            finally:
                editor.namespace.pop('original', None)
                self._cleanup_editor(editor)

    def test_inline_and_file_startup_script_runs_both_in_order_without_echo_or_record(self):
        with tempfile.TemporaryDirectory() as folder:
            script_file = Path(folder) / 'startup_hook.py'
            script_file.write_text(
                "startup_order.append('file')\nprint('from file')\n",
                encoding='utf-8',
            )
            settings = SettingsModel(settings_dir=folder)
            data = settings.read_settings()
            data.update(
                clear_execute=True,
                echo_executed_code=True,
                record_execution_time=True,
                startup_script_enabled=True,
                startup_script_mode='inline_and_file',
                startup_script_path=str(script_file),
                startup_script_code="startup_order = ['inline']\nprint('from inline')",
            )
            settings.write_settings(data)

            editor = None
            try:
                editor = scriptEditorClass(settings_dir=folder)
                editor.show()
                for _ in range(3):
                    self.app.processEvents()

                self.assertEqual(editor.namespace.get('startup_order'), ['inline', 'file'])
                output_text = editor.out.toPlainText()
                self.assertIn('from inline', output_text)
                self.assertIn('from file', output_text)
                self.assertNotIn("startup_order = ['inline']", output_text)
                self.assertNotIn("startup_order.append('file')", output_text)
                self.assertEqual(editor.out.executions, [])
                self.assertEqual(editor.output_navigation.selector.count(), 0)
            finally:
                editor.namespace.pop('startup_order', None)
                self._cleanup_editor(editor)

    def test_configure_startup_script_persists_dialog_size_and_both_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = SettingsModel(settings_dir=folder)
            data = settings.read_settings()
            data.update(startup_script_enabled=False, startup_script_mode='file')
            settings.write_settings(data)

            editor = None
            reloaded = None
            try:
                editor = scriptEditorClass(settings_dir=folder)
                editor.show()
                for _ in range(3):
                    self.app.processEvents()

                observed = {}

                def select_both_and_resize():
                    dialogs = [d for d in editor.findChildren(QDialog) if d.isVisible()]
                    if not dialogs:
                        QTimer.singleShot(10, select_both_and_resize)
                        return
                    dialog = dialogs[-1]
                    combo = dialog.findChild(QComboBox)
                    both_index = combo.findData('inline_and_file')
                    observed['both_index'] = both_index
                    observed['both_label'] = combo.itemText(both_index)
                    combo.setCurrentIndex(both_index)
                    self.app.processEvents()

                    file_le = dialog.findChild(QLineEdit)
                    browse_btn = next(
                        btn for btn in dialog.findChildren(QPushButton)
                        if btn.text() == 'Browse...'
                    )
                    observed['file_enabled'] = file_le.isEnabled()
                    observed['browse_enabled'] = browse_btn.isEnabled()
                    observed['inline_enabled'] = dialog._startup_script_editor.isEnabled()
                    observed['inline_section_visible'] = dialog._startup_script_inline_section.isVisible()
                    observed['file_section_visible'] = dialog._startup_script_file_section.isVisible()

                    dialog.resize(760, 610)
                    self.app.processEvents()
                    save_btn = next(
                        btn for btn in dialog.findChildren(QPushButton)
                        if btn.text() == 'Save'
                    )
                    save_btn.click()

                QTimer.singleShot(0, select_both_and_resize)
                editor.configureStartupScript()
                self.app.processEvents()

                self.assertGreaterEqual(observed['both_index'], 0)
                self.assertEqual(observed['both_label'], 'Inline code + File')
                self.assertTrue(observed['file_enabled'])
                self.assertTrue(observed['browse_enabled'])
                self.assertTrue(observed['inline_enabled'])
                self.assertTrue(observed['inline_section_visible'])
                self.assertTrue(observed['file_section_visible'])
                self.assertEqual(editor._current_settings['startup_script_dialog_size'], [760, 610])
                self.assertEqual(editor._current_settings['startup_script_mode'], 'inline_and_file')

                self._cleanup_editor(editor)
                editor = None

                # Simulate a new session reading from disk
                reloaded = scriptEditorClass(settings_dir=folder)
                reloaded.show()
                for _ in range(3):
                    self.app.processEvents()

                restored = {}

                def check_restored_and_cancel_with_resize():
                    dialogs = [d for d in reloaded.findChildren(QDialog) if d.isVisible()]
                    if not dialogs:
                        QTimer.singleShot(10, check_restored_and_cancel_with_resize)
                        return
                    dialog = dialogs[-1]
                    combo = dialog.findChild(QComboBox)
                    file_le = dialog.findChild(QLineEdit)
                    browse_btn = next(
                        btn for btn in dialog.findChildren(QPushButton)
                        if btn.text() == 'Browse...'
                    )
                    restored['size'] = [dialog.width(), dialog.height()]
                    restored['mode'] = combo.currentData()
                    restored['file_enabled'] = file_le.isEnabled()
                    restored['browse_enabled'] = browse_btn.isEnabled()
                    restored['inline_enabled'] = dialog._startup_script_editor.isEnabled()

                    dialog.resize(820, 640)
                    self.app.processEvents()
                    cancel_btn = next(
                        btn for btn in dialog.findChildren(QPushButton)
                        if btn.text() == 'Cancel'
                    )
                    cancel_btn.click()

                QTimer.singleShot(0, check_restored_and_cancel_with_resize)
                reloaded.configureStartupScript()
                self.app.processEvents()

                self.assertEqual(restored['size'], [760, 610])
                self.assertEqual(restored['mode'], 'inline_and_file')
                self.assertTrue(restored['file_enabled'])
                self.assertTrue(restored['browse_enabled'])
                self.assertTrue(restored['inline_enabled'])

                saved = SettingsModel(settings_dir=folder).read_settings_from_disk()
                self.assertEqual(saved['startup_script_dialog_size'], [820, 640])
                self.assertEqual(saved['startup_script_mode'], 'inline_and_file')
            finally:
                self._cleanup_editor(editor)
                self._cleanup_editor(reloaded)

    def test_configure_startup_script_file_and_both_modes_edit_and_save_file(self):
        with tempfile.TemporaryDirectory() as folder:
            first_py = Path(folder) / 'first.py'
            second_py = Path(folder) / 'second.py'
            first_py.write_text("first_val = 1\n", encoding='utf-8')
            second_py.write_text("second_val = 2\n", encoding='utf-8')

            settings = SettingsModel(settings_dir=folder)
            data = settings.read_settings()
            data.update(
                startup_script_enabled=True,
                startup_script_mode='file',
                startup_script_path=str(first_py),
                startup_script_code="keep_me = 1\n",
            )
            settings.write_settings(data)

            editor = None
            try:
                editor = scriptEditorClass(settings_dir=folder)
                editor.show()
                for _ in range(3):
                    self.app.processEvents()

                observed = {}

                def edit_file_and_save():
                    dialogs = [d for d in editor.findChildren(QDialog) if d.isVisible()]
                    if not dialogs:
                        QTimer.singleShot(10, edit_file_and_save)
                        return
                    dialog = dialogs[-1]
                    inline_editor = dialog._startup_script_editor
                    file_editor = dialog._startup_script_file_editor
                    file_code = file_editor.tab.current()
                    file_le = dialog.findChild(QLineEdit)

                    observed['file_editor_type'] = isinstance(file_editor, scriptEditorClass)
                    observed['file_editor_compact'] = file_editor.compact
                    observed['file_editor_isolated'] = file_editor._isolated
                    observed['initial_inline_visible'] = dialog._startup_script_inline_section.isVisible()
                    observed['initial_file_visible'] = dialog._startup_script_file_section.isVisible()
                    observed['initial_label'] = dialog._startup_script_file_label.text()
                    observed['initial_readonly'] = file_code.isReadOnly()
                    observed['initial_text'] = file_code.toPlainText()

                    file_le.setText(str(second_py))
                    self.app.processEvents()
                    observed['switched_text'] = file_code.toPlainText()
                    observed['switched_readonly'] = file_code.isReadOnly()

                    file_code.setPlainText("second_val = 22\n")
                    save_btn = next(
                        btn for btn in dialog.findChildren(QPushButton)
                        if btn.text() == 'Save'
                    )
                    save_btn.click()

                QTimer.singleShot(0, edit_file_and_save)
                editor.configureStartupScript()
                self.app.processEvents()

                self.assertTrue(observed['file_editor_type'])
                self.assertTrue(observed['file_editor_compact'])
                self.assertTrue(observed['file_editor_isolated'])
                self.assertFalse(observed['initial_inline_visible'])
                self.assertTrue(observed['initial_file_visible'])
                self.assertEqual(observed['initial_label'], 'File script:')
                self.assertFalse(observed['initial_readonly'])
                self.assertEqual(observed['initial_text'], "first_val = 1\n")
                self.assertEqual(observed['switched_text'], "second_val = 2\n")
                self.assertFalse(observed['switched_readonly'])

                self.assertEqual(second_py.read_text(encoding='utf-8'), "second_val = 22\n")
                saved = SettingsModel(settings_dir=folder).read_settings_from_disk()
                self.assertEqual(saved['startup_script_mode'], 'file')
                self.assertEqual(saved['startup_script_path'], str(second_py))
                self.assertEqual(saved['startup_script_code'], "keep_me = 1\n")

                # Switch to Inline code + File mode, edit both editors, and verify both save
                both_observed = {}

                def edit_both_and_save():
                    dialogs = [d for d in editor.findChildren(QDialog) if d.isVisible()]
                    if not dialogs:
                        QTimer.singleShot(10, edit_both_and_save)
                        return
                    dialog = dialogs[-1]
                    combo = dialog.findChild(QComboBox)
                    combo.setCurrentIndex(combo.findData('inline_and_file'))
                    self.app.processEvents()

                    inline_code = dialog._startup_script_editor.tab.current()
                    file_code = dialog._startup_script_file_editor.tab.current()
                    both_observed['inline_visible'] = dialog._startup_script_inline_section.isVisible()
                    both_observed['file_visible'] = dialog._startup_script_file_section.isVisible()
                    both_observed['inline_readonly'] = inline_code.isReadOnly()
                    both_observed['file_readonly'] = file_code.isReadOnly()

                    inline_code.setPlainText("keep_me = 99\n")
                    file_code.setPlainText("second_val = 999\n")
                    save_btn = next(
                        btn for btn in dialog.findChildren(QPushButton)
                        if btn.text() == 'Save'
                    )
                    save_btn.click()

                QTimer.singleShot(0, edit_both_and_save)
                editor.configureStartupScript()
                self.app.processEvents()

                self.assertTrue(both_observed['inline_visible'])
                self.assertTrue(both_observed['file_visible'])
                self.assertFalse(both_observed['inline_readonly'])
                self.assertFalse(both_observed['file_readonly'])
                self.assertEqual(second_py.read_text(encoding='utf-8'), "second_val = 999\n")
                saved = SettingsModel(settings_dir=folder).read_settings_from_disk()
                self.assertEqual(saved['startup_script_mode'], 'inline_and_file')
                self.assertEqual(saved['startup_script_code'], "keep_me = 99\n")

                # Editing the file editor and clicking Cancel must not modify the file on disk
                def edit_file_and_cancel():
                    dialogs = [d for d in editor.findChildren(QDialog) if d.isVisible()]
                    if not dialogs:
                        QTimer.singleShot(10, edit_file_and_cancel)
                        return
                    dialog = dialogs[-1]
                    dialog._startup_script_file_editor.tab.current().setPlainText("discarded = True\n")
                    cancel_btn = next(
                        btn for btn in dialog.findChildren(QPushButton)
                        if btn.text() == 'Cancel'
                    )
                    cancel_btn.click()

                QTimer.singleShot(0, edit_file_and_cancel)
                editor.configureStartupScript()
                self.app.processEvents()

                self.assertEqual(second_py.read_text(encoding='utf-8'), "second_val = 999\n")
            finally:
                self._cleanup_editor(editor)

    def test_configure_startup_script_creates_new_file_after_confirmation(self):
        with tempfile.TemporaryDirectory() as folder:
            new_py = Path(folder) / 'sub' / 'new_startup.py'
            settings = SettingsModel(settings_dir=folder)
            data = settings.read_settings()
            data.update(
                startup_script_enabled=True,
                startup_script_mode='file',
                startup_script_path='',
            )
            settings.write_settings(data)

            editor = None
            try:
                editor = scriptEditorClass(settings_dir=folder)
                editor.show()
                for _ in range(3):
                    self.app.processEvents()

                observed = {}
                exec_attr = 'exec' if hasattr(QMessageBox, 'exec') else 'exec_'
                replies = [QMessageBox.Cancel, QMessageBox.Ok]

                def fake_msg_exec(msg_box):
                    observed.setdefault('prompts', []).append(
                        (msg_box.windowTitle(), msg_box.text())
                    )
                    return replies.pop(0)

                def interact():
                    dialogs = [d for d in editor.findChildren(QDialog) if d.isVisible()]
                    if not dialogs:
                        QTimer.singleShot(10, interact)
                        return
                    dialog = dialogs[-1]
                    file_le = dialog.findChild(QLineEdit)
                    file_code = dialog._startup_script_file_editor.tab.current()
                    save_btn = next(
                        btn for btn in dialog.findChildren(QPushButton)
                        if btn.text() == 'Save'
                    )

                    file_le.setText(str(new_py))
                    self.app.processEvents()
                    observed['readonly_for_new'] = file_code.isReadOnly()
                    file_code.setPlainText("created_flag = True\n")

                    # First Save cancels creation: dialog stays open and file is not created
                    save_btn.click()
                    self.app.processEvents()
                    observed['exists_after_cancel'] = new_py.exists()
                    observed['dialog_visible_after_cancel'] = dialog.isVisible()
                    observed['text_after_cancel'] = file_code.toPlainText()

                    # Second Save confirms creation: file is created and dialog closes
                    save_btn.click()

                with patch.object(QMessageBox, exec_attr, new=fake_msg_exec):
                    QTimer.singleShot(0, interact)
                    editor.configureStartupScript()
                    self.app.processEvents()

                self.assertFalse(observed['readonly_for_new'])
                self.assertFalse(observed['exists_after_cancel'])
                self.assertTrue(observed['dialog_visible_after_cancel'])
                self.assertEqual(observed['text_after_cancel'], "created_flag = True\n")
                self.assertEqual(len(observed['prompts']), 2)
                self.assertEqual(observed['prompts'][0][0], 'Create startup script')
                self.assertIn(str(new_py), observed['prompts'][0][1])

                self.assertTrue(new_py.is_file())
                self.assertEqual(new_py.read_text(encoding='utf-8'), "created_flag = True\n")
                saved = SettingsModel(settings_dir=folder).read_settings_from_disk()
                self.assertEqual(saved['startup_script_mode'], 'file')
                self.assertEqual(saved['startup_script_path'], str(new_py))
            finally:
                self._cleanup_editor(editor)


if __name__ == '__main__':
    unittest.main()
