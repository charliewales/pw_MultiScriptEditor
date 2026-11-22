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


if __name__ == "__main__":
    unittest.main()
