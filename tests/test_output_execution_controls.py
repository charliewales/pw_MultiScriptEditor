"""Execution controls retain their position while scroll bars appear and disappear."""

import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'multi_script_editor'))

from scriptEditor import scriptEditorClass
from vendor.Qt.QtCore import QPoint, Qt
from vendor.Qt.QtWidgets import QApplication


class OutputExecutionControlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.editor = scriptEditorClass(settings_dir=self.folder.name)
        self.editor.resize(1000, 750)
        self.editor.show()
        self.editor.clear_output()
        self.editor.out.wordWrap(False)
        self.app.processEvents()

    def tearDown(self):
        for index in range(self.editor.tab.count()):
            self.editor.tab.widget(index).edit.document().setModified(False)
        self.editor.close()
        self.editor.saveSession = lambda *args, **kwargs: None
        self.editor.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def test_combo_goes_to_end_and_reselection_returns_from_start_to_end(self):
        self.editor.execute_command_requested.emit("print('first')", False, False)
        self.editor.execute_command_requested.emit("print('second')", False, False)
        output = self.editor.out
        nav = self.editor.output_navigation
        self.assertFalse(hasattr(nav, 'previous_button'))
        self.assertFalse(hasattr(nav, 'next_button'))
        self.assertEqual(nav.start_button.text(), '')
        self.assertEqual(nav.end_button.text(), '')
        self.assertFalse(nav.start_button.icon().isNull())
        self.assertFalse(nav.end_button.icon().isNull())
        nav.selector.setCurrentIndex(0)
        self.assertEqual(output.textCursor().blockNumber(), output.executions[0]['end'].blockNumber())
        nav.start_button.click()
        self.assertEqual(output.textCursor().blockNumber(), output.executions[0]['start'].blockNumber())
        nav.selector.activated.emit(0)
        self.assertEqual(output.textCursor().blockNumber(), output.executions[0]['end'].blockNumber())
        self.app.processEvents()
        self.assertLess(nav.start_button.geometry().right(), nav.end_button.x())
        self.assertLess(nav.end_button.geometry().right(), nav.selector.x())
        nav.start_button.click()
        nav.end_button.click()
        self.assertEqual(output.textCursor().blockNumber(), output.executions[0]['end'].blockNumber())

    def test_selecting_running_execution_goes_to_latest_log(self):
        output = self.editor.out
        output.begin_execution(datetime.now(), 'Running', show_timestamps=False)
        output.showMessage('latest log')
        self.editor.output_navigation.selector.activated.emit(0)
        self.assertEqual(output.textCursor().block().text(), 'latest log')

    def test_scrollbar_space_keeps_controls_and_viewport_in_place(self):
        if self.editor.out_wordWrap_act.isChecked():
            self.editor.out_wordWrap_act.trigger()
        self.app.processEvents()
        output = self.editor.out
        start = self.editor.output_navigation.start_button
        stop = output.stop_button
        before = (start.mapToGlobal(QPoint()), stop.mapToGlobal(QPoint()), output.viewport().geometry())
        output.showMessage('long output ' * 500)
        self.app.processEvents()
        self.app.processEvents()
        self.assertTrue(output.horizontalScrollBar().isVisible())
        self.assertEqual((start.mapToGlobal(QPoint()), stop.mapToGlobal(QPoint()), output.viewport().geometry()), before)
        output.clear()
        output.showMessage('short\n' * 200)
        self.app.processEvents()
        self.app.processEvents()
        self.assertTrue(output.verticalScrollBar().isVisible())
        self.assertFalse(output.horizontalScrollBar().isVisible())
        self.assertEqual((start.mapToGlobal(QPoint()), stop.mapToGlobal(QPoint()), output.viewport().geometry()), before)

    def test_stop_icon_counter_is_in_execution_toolbar_and_keeps_its_size(self):
        output = self.editor.out
        stop = output.stop_button
        self.assertTrue(self.editor.toolBar.isAncestorOf(stop))
        self.assertFalse(stop.isEnabled())
        self.assertEqual(stop.toolButtonStyle(), Qt.ToolButtonIconOnly)
        geometry = stop.geometry()
        idle_image = stop.icon().pixmap(stop.iconSize()).toImage()
        output.set_active_execution_count(2)
        self.app.processEvents()
        self.assertTrue(stop.isEnabled())
        self.assertEqual(stop.active_count, 2)
        self.assertIn('2 active', stop.toolTip())
        self.assertEqual(stop.geometry(), geometry)
        image = stop.icon().pixmap(stop.iconSize()).toImage()
        if self.app.platformName() != 'offscreen':
            self.assertNotEqual(image, idle_image)
        self.assertTrue(any(image.pixelColor(x, y).red() > 180 and image.pixelColor(x, y).green() < 120
                            for x in range(image.width()) for y in range(image.height())))
        self.editor.showExecutionNavigation_act.setChecked(False)
        self.editor.showOutput_act.setChecked(False)
        self.app.processEvents()
        self.assertTrue(stop.isVisible())
        output.set_active_execution_count(0)
        self.assertFalse(stop.isEnabled())
