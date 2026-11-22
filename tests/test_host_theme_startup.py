"""Host QSS must not override the editor theme on its first display."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'multi_script_editor'))

from core.settings_model import SettingsModel
from scriptEditor import scriptEditorClass
from vendor.Qt.QtGui import QColor
from vendor.Qt.QtWidgets import QApplication, QWidget


class HostThemeStartupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_first_display_matches_reapplied_theme_with_styled_host(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = SettingsModel(settings_dir=folder)
            data = settings.read_settings()
            data.update(theme='Monokai', maximized=False,
                        startup_script_enabled=False)
            settings.write_settings(data)
            host = QWidget()
            host.setStyleSheet(
                'QWidget { background-color: #383838; } '
                'QTabBar::tab { background: #555555; }'
            )
            editor = scriptEditorClass(host, settings_dir=folder)
            try:
                editor.show()
                for _ in range(3):
                    self.app.processEvents()
                gutter = editor.tab.currentWidget().lineNum
                widgets = (editor.tab.tabBar(), gutter)
                initial = [widget.grab().toImage() for widget in widgets]
                self.assertEqual(
                    gutter.palette().window().color(),
                    QColor(*editor._current_colors_cache['window']),
                )
                editor.applyTheme('Monokai')
                for _ in range(3):
                    self.app.processEvents()
                reapplied = [widget.grab().toImage() for widget in widgets]
                self.assertEqual(initial, reapplied)
            finally:
                editor.close()
                editor.saveSession = lambda *args, **kwargs: None
                editor.deleteLater()
                host.deleteLater()
                self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
