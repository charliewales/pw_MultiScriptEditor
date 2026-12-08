import ast
from types import SimpleNamespace

import pytest

from multi_script_editor import managers
from multi_script_editor.core.settings_model import SnippetsModel
from multi_script_editor.scriptEditor import scriptEditorClass


@pytest.mark.parametrize('host, title, module', [
    ('maya', 'Maya', 'maya.cmds'),
    ('nuke', 'Nuke', 'nuke'),
    ('hou', 'Houdini', 'hou'),
    ('blender', 'Blender', 'bpy'),
    (None, None, None),
    ('unknown', None, None),
])
def test_defaults_match_active_host(monkeypatch, host, title, module):
    monkeypatch.setattr(managers, 'context', host)
    snippets = SnippetsModel.get_defaults()['snippets']
    assert 'Qt: Basic Window' in snippets
    examples = {name: code for name, code in snippets.items() if name != 'Qt: Basic Window'}
    if title is None:
        assert examples == {}
    else:
        assert list(examples) == [title + ': Basic Scene']
        tree = ast.parse(examples[title + ': Basic Scene'])
        assert isinstance(tree.body[0], ast.Import)
        assert tree.body[0].names[0].name == module
        compile(tree, title, 'exec')


def test_user_snippets_survive_merge_and_save(monkeypatch, tmp_path):
    monkeypatch.setattr(managers, 'context', 'maya')
    editor = SimpleNamespace(settings_dir=str(tmp_path))
    model = SnippetsModel(owner=editor)
    custom = {'Maya: Basic Scene': 'print("custom")', 'My snippet': 'value = 1'}
    model.write_settings({'snippets': custom})

    merged = scriptEditorClass._get_snippets(editor)
    assert merged['Maya: Basic Scene'] == custom['Maya: Basic Scene']
    assert merged['My snippet'] == custom['My snippet']
    assert 'Qt: Basic Window' in merged

    scriptEditorClass._save_snippets(editor, merged)
    assert model.read_settings_from_disk()['snippets'] == custom


def test_builtin_snippets_are_not_saved_as_user_content(monkeypatch, tmp_path):
    monkeypatch.setattr(managers, 'context', 'blender')
    editor = SimpleNamespace(settings_dir=str(tmp_path))
    merged = scriptEditorClass._get_snippets(editor)
    assert 'Blender: Basic Scene' in merged
    scriptEditorClass._save_snippets(editor, merged)
    assert editor._snippets_model.read_settings_from_disk()['snippets'] == {}

    monkeypatch.setattr(managers, 'context', 'nuke')
    merged = scriptEditorClass._get_snippets(editor)
    assert 'Nuke: Basic Scene' in merged
    assert 'Blender: Basic Scene' not in merged
