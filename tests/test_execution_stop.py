"""Stop applies to the innermost execution and leaves paused scripts available."""

import os
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'multi_script_editor'))

from core.execution_manager import ExecutionManager, ExecutionStopped
from scriptEditor import scriptEditorClass
from vendor.Qt.QtCore import QTimer
from vendor.Qt.QtGui import QFont
from vendor.Qt.QtWidgets import QApplication


LOOP = 'try:\n    for value in range(1000000):\n        last_value = value\nfinally:\n    cleaned = True\ncompleted = True'


class ExecutionStopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_stop_without_print_runs_finally_and_restores_stdout_and_trace(self):
        manager = ExecutionManager()
        counts = []
        manager.active_count_changed.connect(counts.append)
        namespace = {}
        stdout = sys.stdout
        trace = sys.gettrace()
        QTimer.singleShot(10, manager.request_stop)
        with self.assertRaises(ExecutionStopped):
            manager.run_command(LOOP, namespace, lambda text: None, lambda: None)
        self.assertTrue(namespace['cleaned'])
        self.assertNotIn('completed', namespace)
        self.assertEqual(counts, [1, 0])
        self.assertIs(sys.stdout, stdout)
        self.assertIs(sys.gettrace(), trace)

    def test_stop_only_inner_execution_and_resume_outer(self):
        manager = ExecutionManager()
        counts = []
        manager.active_count_changed.connect(counts.append)
        inner = {}
        outer = {}
        stopped = []

        def nested():
            QTimer.singleShot(10, manager.request_stop)
            try:
                manager.run_command(LOOP, inner, lambda text: None, lambda: None)
            except ExecutionStopped:
                stopped.append('inner')

        QTimer.singleShot(0, nested)
        self.assertTrue(manager.run_command(LOOP, outer, lambda text: None, lambda: None))
        self.assertEqual(stopped, ['inner'])
        self.assertTrue(inner['cleaned'])
        self.assertNotIn('completed', inner)
        self.assertTrue(outer['completed'])
        self.assertEqual(counts, [1, 2, 1, 0])

    def test_two_stop_requests_stop_inner_then_resumed_outer(self):
        manager = ExecutionManager()
        counts = []
        manager.active_count_changed.connect(counts.append)
        stopped = []

        def nested():
            QTimer.singleShot(10, manager.request_stop)
            try:
                manager.run_command(LOOP, {}, lambda text: None, lambda: None)
            except ExecutionStopped:
                stopped.append('inner')
            QTimer.singleShot(10, manager.request_stop)

        QTimer.singleShot(0, nested)
        try:
            manager.run_command(LOOP, {}, lambda text: None, lambda: None)
        except ExecutionStopped:
            stopped.append('outer')
        self.assertEqual(stopped, ['inner', 'outer'])
        self.assertEqual(counts, [1, 2, 1, 0])

    def test_error_system_exit_and_idle_stop_leave_no_active_execution(self):
        manager = ExecutionManager()
        counts = []
        manager.active_count_changed.connect(counts.append)
        output = []
        closed = []
        manager.request_stop()
        self.assertFalse(manager.run_command("raise ValueError('test')", {}, output.append, lambda: None))
        self.assertIn('ValueError: test', '\n'.join(output))
        self.assertNotIn('SyntaxError', '\n'.join(output))
        self.assertNotIn('execution_manager.py', '\n'.join(output))
        self.assertTrue(manager.run_command('raise SystemExit()', {}, output.append, lambda: closed.append(True)))
        self.assertEqual(closed, [True])
        self.assertEqual(counts, [1, 0, 1, 0])
        manager.request_stop()

    def test_stop_does_not_interrupt_long_finally_cleanup_a_second_time(self):
        manager = ExecutionManager()
        namespace = {}
        QTimer.singleShot(10, manager.request_stop)
        code = ('try:\n    for value in range(10000000):\n        running = value\n'
                'finally:\n    for value in range(2000000):\n        cleanup_progress = value\n'
                '    cleaned = True')
        with self.assertRaises(ExecutionStopped):
            manager.run_command(code, namespace, lambda text: None, lambda: None)
        self.assertTrue(namespace['cleaned'])
        self.assertEqual(namespace['cleanup_progress'], 1999999)

    def test_existing_trace_is_restored_after_stop(self):
        manager = ExecutionManager()
        original = sys.gettrace()
        events = []

        def local_trace(frame, event, arg):
            events.append(event)
            return local_trace

        def existing_trace(frame, event, arg):
            return local_trace if frame.f_code.co_filename == '<string>' else None

        try:
            sys.settrace(existing_trace)
            QTimer.singleShot(10, manager.request_stop)
            with self.assertRaises(ExecutionStopped):
                manager.run_command(LOOP, {}, lambda text: None, lambda: None)
            self.assertIs(sys.gettrace(), existing_trace)
            self.assertIn('line', events)
        finally:
            sys.settrace(original)

    @unittest.skipUnless(hasattr(sys, 'monitoring'), 'Requires Python 3.12 monitoring')
    def test_monitoring_samples_events_and_releases_its_tool_after_stop(self):
        monitoring = sys.monitoring
        original_tools = [monitoring.get_tool(i) for i in range(6)]
        register = monitoring.register_callback
        events = []

        def counted_register(tool, event, callback):
            if callback is None:
                return register(tool, event, None)

            def counted(*args):
                events.append(event)
                return callback(*args)

            return register(tool, event, counted)

        manager = ExecutionManager()
        QTimer.singleShot(60, manager.request_stop)
        with mock.patch.object(monitoring, 'register_callback', side_effect=counted_register):
            with self.assertRaises(ExecutionStopped):
                manager.run_command('for value in range(10000000): pass', {}, lambda text: None, lambda: None)
        self.assertGreater(len(events), 0)
        self.assertLess(len(events), 1000)
        self.assertEqual([monitoring.get_tool(i) for i in range(6)], original_tools)

    @unittest.skipUnless(hasattr(sys, 'monitoring'), 'Requires Python 3.12 monitoring')
    def test_busy_monitoring_tools_fall_back_without_modifying_other_tools(self):
        monitoring = sys.monitoring
        reserved = []
        try:
            for tool in range(6):
                if monitoring.get_tool(tool) is None:
                    monitoring.use_tool_id(tool, 'Stop regression test')
                    reserved.append(tool)
            original_tools = [monitoring.get_tool(i) for i in range(6)]
            manager = ExecutionManager()
            QTimer.singleShot(10, manager.request_stop)
            with self.assertRaises(ExecutionStopped):
                manager.run_command(LOOP, {}, lambda text: None, lambda: None)
            self.assertEqual([monitoring.get_tool(i) for i in range(6)], original_tools)
        finally:
            for tool in reserved:
                monitoring.free_tool_id(tool)


class ExecutionStopWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.editor = scriptEditorClass(settings_dir=self.folder.name)
        self.editor.clear_output()

    def tearDown(self):
        self.editor.close()
        self.editor.saveSession = lambda *args, **kwargs: None
        self.editor.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def execute(self, code):
        self.editor.execute_command_requested.emit(code, False, False)

    def test_stop_button_cancels_current_run_and_updates_summary(self):
        output = self.editor.out
        button = output.stop_button
        states = []
        self.editor._exec_manager.active_count_changed.connect(lambda count: states.append(button.text()))
        self.assertFalse(button.isEnabled())
        QTimer.singleShot(10, button.click)
        self.execute(LOOP)
        self.assertEqual(states, ['Stop (1)', 'Stop (0)'])
        self.assertFalse(button.isEnabled())
        self.assertEqual(output.executions[-1]['success'], 'stopped')
        self.assertIn('Stopped', output.toPlainText())
        self.assertIn('Stopped', self.editor.output_navigation.selector.currentText())
        self.assertTrue(self.editor.namespace['cleaned'])

    def test_nested_button_stop_leaves_outer_running_and_count_correct(self):
        output = self.editor.out
        button = output.stop_button
        states = []
        self.editor._exec_manager.active_count_changed.connect(lambda count: states.append(button.text()))

        def nested():
            QTimer.singleShot(10, button.click)
            self.execute(LOOP)

        QTimer.singleShot(0, nested)
        self.execute('for value in range(100000):\n    outer_last = value\nouter_completed = True')
        self.assertEqual(states, ['Stop (1)', 'Stop (2)', 'Stop (1)', 'Stop (0)'])
        self.assertEqual([record['success'] for record in output.executions], [True, 'stopped'])
        self.assertTrue(self.editor.namespace['outer_completed'])

    def test_stop_button_keeps_output_font_and_remains_when_navigation_hidden(self):
        self.editor.show()
        self.editor.showExecutionNavigation_act.setChecked(False)
        output = self.editor.out
        output.setFont(QFont('Consolas', 16))
        self.app.processEvents()
        self.assertFalse(output.stop_button.isHidden())
        self.assertEqual(output.stop_button.font().family(), output.font().family())
        self.assertEqual(output.stop_button.font().pointSize(), output.font().pointSize())
        self.assertTrue(output.stop_button.statusTip())
        self.assertGreater(output.stop_button.y(), output.viewport().geometry().bottom())
        self.assertTrue(output.contentsRect().contains(output.stop_button.geometry()))


if __name__ == '__main__':
    unittest.main()
