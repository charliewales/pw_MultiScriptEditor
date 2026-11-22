import sys
import unittest
from pathlib import Path


PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "multi_script_editor"
sys.path.insert(0, str(PACKAGE_ROOT))

from core.autocomplete_provider import AutocompleteProvider


class AutocompleteDictUnionTests(unittest.TestCase):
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

    def test_attribute_get_ignores_unrelated_local_update(self):
        cases = (
            (
                "same_method",
                "class Service:\n"
                "    def __init__(self, config):\n"
                "        self.config = {'host': 'localhost'}\n"
                "        config.update({'secret': 1})\n"
                "        self.config.get(\n",
                5,
                24,
                {'"host"'},
            ),
            (
                "later_method",
                "class Service:\n"
                "    def __init__(self, config):\n"
                "        self.config = {'host': 'localhost'}\n"
                "        config.update({'secret': 1})\n"
                "    def connect(self):\n"
                "        self.config.get(\n",
                6,
                24,
                {'"host"'},
            ),
            (
                "annotated_attribute",
                "class Service:\n"
                "    def __init__(self, config):\n"
                "        self.config: dict = {'host': 'localhost'}\n"
                "        config.update({'secret': 1})\n"
                "        self.config.get(\n",
                5,
                24,
                {'"host"'},
            ),
            (
                "class_body_bare_name_update_kept",
                "class Service:\n"
                "    config = {'host': 'localhost'}\n"
                "    config.update({'port': 80})\n"
                "    def connect(self):\n"
                "        self.config.get(\n",
                5,
                24,
                {'"host"', '"port"'},
            ),
        )
        provider = AutocompleteProvider()
        for label, text, line, column, expected in cases:
            with self.subTest(case=label):
                items = provider.get_completions(
                    text, line, column, namespace={}, static_only=True, fuzzy=False,
                )
                self.assertEqual({item.name for item in items}, expected)

    def test_semicolon_separated_update_position_filtering(self):
        cases = (
            (
                "post_cursor_update_excluded",
                "config = {'alpha': 1}\n"
                "config.get(); config.update({'after_cursor': 2})\n",
                2,
                11,
                {'"alpha"'},
            ),
            (
                "same_line_definition_and_update",
                "config = {'alpha': 1}; config.update({'beta': 2})\n"
                "config.get(\n",
                2,
                11,
                {'"alpha"', '"beta"'},
            ),
            (
                "all_three_on_one_line",
                "config = {'alpha': 1}; config.update({'beta': 2}); config.get(",
                1,
                62,
                {'"alpha"', '"beta"'},
            ),
            (
                "before_included_after_excluded_on_same_line",
                "config = {'alpha': 1}\n"
                "config.update({'before': 2}); config.get(); config.update({'after': 3})\n",
                2,
                41,
                {'"alpha"', '"before"'},
            ),
            (
                "multiple_updates_before_unclosed_get",
                "config = {'alpha': 1}\n"
                "config.update({'beta': 2}); config.update([('gamma', 3)], delta=4); config.get(",
                2,
                79,
                {'"alpha"', '"beta"', '"gamma"', '"delta"'},
            ),
            (
                "incomplete_try_inline_does_not_leak_post_cursor_update",
                "config = {'alpha': 1}\n"
                "try: config.update({'before': 2}); config.get(); config.update({'after': 3})\n",
                2,
                46,
                {'"alpha"'},
            ),
            (
                "incomplete_lambda_shadowing_does_not_leak",
                "config = {'alpha': 1}\n"
                "fn = lambda config: config.update({'shadowed': 2}) +\n"
                "config.get(\n",
                3,
                11,
                {'"alpha"'},
            ),
            (
                "incomplete_conditional_expr_does_not_leak",
                "config = {'alpha': 1}\n"
                "x = 1 if False else config.update({'in_else': 2}) +\n"
                "config.get(\n",
                3,
                11,
                {'"alpha"'},
            ),
            (
                "incomplete_if_else_branch_does_not_leak",
                "config = {'alpha': 1}\n"
                "if False: config.update({'branch': 2})\n"
                "else\n"
                "config.get(\n",
                4,
                11,
                {'"alpha"'},
            ),
            (
                "error_node_semicolon_prefix_before_trailing_syntax_error",
                "config = {'alpha': 1}\n"
                "config.update({'beta': 2}); config.get() +\n",
                2,
                39,
                {'"alpha"', '"beta"'},
            ),
            (
                "error_node_multiple_semicolon_prefixes_before_trailing_error",
                "config = {'alpha': 1}\n"
                "config.update({'beta': 2}); config.update({'gamma': 3}); x = 1 +\n"
                "config.get(\n",
                3,
                11,
                {'"alpha"', '"beta"', '"gamma"'},
            ),
            (
                "error_node_prefix_included_and_post_cursor_excluded",
                "config = {'alpha': 1}\n"
                "config.update({'before': 2}); config.get(); config.update({'after': 3}); x = 1 +\n",
                2,
                41,
                {'"alpha"', '"before"'},
            ),
            (
                "definition_on_error_line_does_not_leak_nested_lambda",
                "config = {'alpha': 1}; fn = lambda config: config.update({'shadowed': 2}) +\n"
                "config.get(\n",
                2,
                11,
                {'"alpha"'},
            ),
            (
                "definition_and_update_on_error_line_keeps_prefix_only",
                "config = {'alpha': 1}; config.update({'beta': 2}); fn = lambda config: config.update({'shadowed': 3}) +\n"
                "config.get(\n",
                2,
                11,
                {'"alpha"', '"beta"'},
            ),
            (
                "definition_on_error_line_still_reads_next_line_update",
                "config = {'alpha': 1}; x = 1 +\n"
                "config.update({'beta': 2})\n"
                "config.get(\n",
                3,
                11,
                {'"alpha"', '"beta"'},
            ),
        )
        provider = AutocompleteProvider()
        for label, text, line, column, expected in cases:
            with self.subTest(case=label):
                items = provider.get_completions(
                    text, line, column, namespace={}, static_only=True, fuzzy=False,
                )
                self.assertEqual({item.name for item in items}, expected)


if __name__ == "__main__":
    unittest.main()
