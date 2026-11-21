import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'multi_script_editor'))

from vendor import Qt as qt
from vendor.Qt.QtCore import QEventLoop, QMimeData, QTimer
from vendor.Qt.QtGui import QTextCursor
from vendor.Qt.QtWidgets import QApplication
from core.autocomplete_provider import CompletionItem
from scriptEditor import scriptEditorClass

QTest = importlib.import_module(qt.__binding__ + '.QtTest').QTest


def wait_for_events():
    loop = QEventLoop()
    QTimer.singleShot(350, loop.quit)
    loop.exec_()


class ClipboardAutocompleteTests(unittest.TestCase):
    def test_clipboard_cancels_without_rearming_and_typing_recovers(self):
        app = QApplication.instance() or QApplication([])
        previous_text = app.clipboard().text()
        try:
            with tempfile.TemporaryDirectory() as folder:
                window = scriptEditorClass(settings_dir=folder)
                window.show()
                edit = window.tab.current()
                window.autocomplete_act.setChecked(True)
                try:
                    for operation in ('copy', 'cut', 'paste', 'mime'):
                        with self.subTest(operation=operation):
                            edit.blockSignals(True)
                            edit.setPlainText('priXYZ')
                            edit.blockSignals(False)
                            cursor = edit.textCursor()
                            cursor.setPosition(3)
                            cursor.setPosition(6, QTextCursor.KeepAnchor)
                            edit.setTextCursor(cursor)
                            edit._suppress_autocomplete = False
                            app.clipboard().setText('nt')
                            edit.completer.updateCompleteList([
                                CompletionItem('print', 'nt', 'function')])
                            app.processEvents()
                            self.assertTrue(edit.completer.isVisible())
                            edit.autocomplete_timer.start(200)
                            with patch.object(window._presenter, 'request_autocomplete', return_value=[]) as request:
                                if operation == 'mime':
                                    mime = QMimeData()
                                    mime.setText('nt')
                                    edit.insertFromMimeData(mime)
                                else:
                                    getattr(edit, operation)()
                                self.assertFalse(edit.autocomplete_timer.isActive())
                                self.assertFalse(edit.completer.isVisible())
                                wait_for_events()
                                request.assert_not_called()
                                edit.multi_cursor_manager.clear()
                                cursor = edit.textCursor()
                                cursor.clearSelection()
                                edit.setTextCursor(cursor)
                                edit.setFocus()
                                QTest.keyClicks(edit, 'a')
                                self.assertTrue(edit.autocomplete_timer.isActive())
                                wait_for_events()
                                request.assert_called_once()
                finally:
                    window.close()
                    app.processEvents()
        finally:
            app.clipboard().setText(previous_text)


if __name__ == '__main__':
    unittest.main()
