import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = PROJECT_ROOT / "multi_script_editor"
sys.path.insert(0, str(PROJECT_ROOT))

from multi_script_editor.core import autocomplete_provider as autocomplete_module  # noqa: E402
from multi_script_editor.core.autocomplete_provider import AutocompleteProvider, CompletionItem  # noqa: E402
from multi_script_editor import managers  # noqa: E402


class AutocompleteProviderTests(unittest.TestCase):
    def test_get_keys_survive_augmented_dict_union(self):
        for setup in (
            "config = dict(alpha=1)",
            "config = {'alpha': 1}",
            "class Custom(dict):\n    pass\nconfig = Custom(alpha=1)",
            "def complete():\n    config = dict(alpha=1)",
        ):
            indent = '    ' if setup.startswith('def ') else ''
            for argument in ('', "'a", "'b"):
                with self.subTest(setup=setup, argument=argument):
                    text = setup + '\n' + indent + "config |= {'beta': 2}\n"
                    text += indent + "config |= {'gamma': 3}\n"
                    text += indent + 'config.get(' + argument
                    items = AutocompleteProvider().get_completions(
                        text, text.count('\n') + 1, len(text.split('\n')[-1]),
                        namespace={}, static_only=True, fuzzy=False,
                    )
                    expected = ({'"alpha"', '"beta"', '"gamma"'} if not argument
                                else {"'alpha'"} if argument == "'a" else {"'beta'"})
                    self.assertEqual({item.name for item in items}, expected)

    def test_provider_uses_canonical_managers_module(self):
        self.assertIs(autocomplete_module.managers, managers)

    def test_completion_item_loads_docstring_once_on_demand(self):
        loader = Mock(return_value="documentation")
        item = CompletionItem(
            "name",
            "complete",
            "function",
            docstring_loader=loader,
        )

        loader.assert_not_called()
        self.assertEqual(item.docstring(), "documentation")
        self.assertEqual(item.docstring(), "documentation")
        loader.assert_called_once_with()

    def test_get_completions_does_not_load_docstrings_eagerly(self):
        completion = Mock()
        completion.name = "result"
        completion.complete = "sult"
        completion.type = "function"
        completion.get_completion_prefix_length.return_value = 2
        completion.docstring.return_value = "documentation"

        interpreter = Mock()
        interpreter.complete.return_value = [completion]
        jedi = Mock()
        jedi.Interpreter.return_value = interpreter

        provider = AutocompleteProvider()
        provider._jedi = jedi
        items = provider.get_completions(
            text="res",
            line=1,
            column=3,
            namespace={"existing": object()},
        )

        completion.docstring.assert_not_called()
        self.assertEqual(items[0].docstring(), "documentation")
        completion.docstring.assert_called_once_with()

    def test_context_completion_preserves_end_char(self):
        provider = AutocompleteProvider()

        with patch.dict(
            "multi_script_editor.core.autocomplete_provider.managers.contextCompleters",
            {"maya": lambda line, namespace: (
                [("result", "sult", True)],
                None,
            )},
        ):
            items = provider.get_completions(
                text='cmds.createNode("re',
                line=1,
                column=19,
                namespace={},
                context="maya",
            )

        self.assertEqual(items[0].name, "result")
        self.assertEqual(items[0].complete, "sult")
        self.assertIs(items[0].end_char, True)


if __name__ == "__main__":
    unittest.main()
