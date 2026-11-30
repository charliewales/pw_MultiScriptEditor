"""Exercise Nuke window lookup without importing the host-only module."""

import ast
from pathlib import Path
import unittest
from unittest.mock import Mock


class NukeWindowParentTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / 'multi_script_editor/managers/_nuke.py'
        tree = ast.parse(path.read_text(encoding='utf-8'))
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                     and node.name in ('getMainWindow', 'showWindow')]
        self.app = Mock()
        self.namespace = {'QApplication': Mock(), 'scriptEditor': Mock(),
                          'Qt': Mock(), '_nuke_window': None}
        self.namespace['scriptEditor'].create_editor_instance.return_value._session_shutdown_saved = False
        self.namespace['QApplication'].instance.return_value = self.app
        exec(compile(ast.Module(body=functions, type_ignores=[]), str(path), 'exec'),
             self.namespace)

    def test_no_application(self):
        self.namespace['QApplication'].instance.return_value = None
        self.assertIsNone(self.namespace['getMainWindow']())

    def test_lookup_includes_derived_host_window(self):
        unrelated = Mock()
        unrelated.inherits.return_value = False
        host = Mock()
        host.inherits.return_value = True
        self.app.topLevelWidgets.return_value = [unrelated, host]
        self.assertIs(self.namespace['getMainWindow'](), host)
        host.inherits.assert_called_once_with('Foundry::UI::DockMainWindow')

    def test_host_created_after_initial_lookup_is_used_at_launch(self):
        self.app.topLevelWidgets.return_value = []
        self.assertIsNone(self.namespace['getMainWindow']())
        host = Mock()
        host.inherits.return_value = True
        self.app.topLevelWidgets.return_value = [host]
        editor = self.namespace['showWindow']()
        self.namespace['scriptEditor'].create_editor_instance.assert_called_once_with(host)
        self.assertIs(self.namespace['showWindow'](), editor)
        self.namespace['scriptEditor'].create_editor_instance.assert_called_once()


if __name__ == '__main__':
    unittest.main()
