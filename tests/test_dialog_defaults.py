import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = PROJECT_ROOT / "multi_script_editor"
sys.path.insert(0, str(PROJECT_ROOT))

from multi_script_editor.vendor.Qt.QtWidgets import QApplication, QMessageBox, QWidget  # noqa: E402
from multi_script_editor.scriptEditor import scriptEditorClass  # noqa: E402


class QuestionHost(QWidget):
    def _apply_dialog_font(self, dialog):
        pass


class WindowStyleHost:
    def __init__(self):
        self._current_settings = {'theme': 'Multi Script Editor'}
        self.splitter = Mock()
        self.horizontal_splitter = Mock()
        self.setStyleSheet = Mock()


class DeferredStyleHost:
    def __init__(self):
        self.setWindowStyle = Mock()


class DialogDefaultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_general_question_defaults_to_yes(self):
        host = QuestionHost()
        default_button = []

        def capture_default(msg_box):
            default_button.append(
                msg_box.standardButton(msg_box.defaultButton())
            )
            return QMessageBox.No

        with patch.object(QMessageBox, "exec", new=capture_default):
            result = scriptEditorClass.show_question_msg(
                host,
                "Question",
                "Continue?",
            )

        self.assertEqual(result, QMessageBox.No)
        self.assertEqual(default_button, [QMessageBox.Yes])
        host.deleteLater()

    def test_window_style_sets_splitter_handle_width_explicitly(self):
        host = WindowStyleHost()

        with patch(
            'multi_script_editor.scriptEditor.design.applyColorToMainStyle',
            return_value='main-style',
        ):
            scriptEditorClass.setWindowStyle(host, {})

        host.setStyleSheet.assert_called_once_with('main-style')
        host.splitter.setHandleWidth.assert_called_once_with(3)
        host.horizontal_splitter.setHandleWidth.assert_called_once_with(3)

    def test_houdini_qt5_style_refresh_is_scheduled_once(self):
        host = DeferredStyleHost()

        with (
            patch('multi_script_editor.scriptEditor.managers.context', 'hou'),
            patch('multi_script_editor.scriptEditor.vendor.Qt.__binding__', 'PySide2'),
            patch('multi_script_editor.scriptEditor.QTimer.singleShot') as single_shot,
        ):
            scriptEditorClass._schedule_houdini_qt5_style_refresh(host)
            scriptEditorClass._schedule_houdini_qt5_style_refresh(host)

        single_shot.assert_called_once_with(0, host.setWindowStyle)

    def test_houdini_pyside6_style_refresh_is_scheduled_once(self):
        host = DeferredStyleHost()

        with (
            patch('multi_script_editor.scriptEditor.managers.context', 'hou'),
            patch('multi_script_editor.scriptEditor.vendor.Qt.__binding__', 'PySide6'),
            patch('multi_script_editor.scriptEditor.QTimer.singleShot') as single_shot,
        ):
            scriptEditorClass._schedule_houdini_qt5_style_refresh(host)
            scriptEditorClass._schedule_houdini_qt5_style_refresh(host)

        single_shot.assert_called_once_with(0, host.setWindowStyle)


if __name__ == "__main__":
    unittest.main()
