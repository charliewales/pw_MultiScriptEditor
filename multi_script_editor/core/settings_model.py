import os
import re
import shutil
from copy import deepcopy

from multi_script_editor.vendor.Qt.QtGui import QFont
from multi_script_editor.core.json_store import locked_json, read_json, write_json


_USE_DEFAULT_FALLBACK = object()
_READ_FAILED = object()


def settings_directory(owner=None):
    while owner is not None:
        directory = getattr(owner, 'settings_dir', None)
        if directory:
            return os.path.abspath(os.path.expanduser(os.fspath(directory)))
        parent = getattr(owner, 'p', None)
        if parent is None:
            getter = getattr(owner, 'parent', None)
            parent = getter() if callable(getter) else None
        owner = parent
    directory = os.environ.get('MSE_SETTINGS_DIR')
    return os.path.abspath(os.path.expanduser(directory)) if directory else None


class SettingsModel:
    settings_filename = 'pw_scriptEditor_pref.json'
    _cached_settings = None
    _directory_caches = {}
    fallback_settings = None
    sanitize_font_weights = True
    create_if_missing = True

    def __init__(self, settings_dir=None, owner=None, *, read_only=False):
        self.read_only = read_only
        if read_only:
            self.create_if_missing = False
        self.settings_dir = (os.path.abspath(os.path.expanduser(os.fspath(settings_dir)))
                             if settings_dir is not None else settings_directory(owner))
        self.path = self._get_settings_file_path()
        self._base_settings = None

    def _get_user_pref_folder(self):
        if self.settings_dir is not None:
            return self.settings_dir
        appData = None
        from multi_script_editor import managers
        if managers.context == 'hou':
            try:
                import hou
                appData = hou.homeHoudiniDirectory()
            except Exception:
                appData = os.getenv('HOUDINI_USER_PREF_DIR')
        elif managers.context == 'maya':
            appData = os.getenv('MAYA_APP_DIR')
        elif managers.context == 'nuke':
            home = os.getenv('HOME') or os.path.expanduser('~')
            appData = os.path.join(home, '.nuke')
        elif managers.context == 'blender':
            try:
                import bpy
                appData = bpy.utils.user_resource('CONFIG')
            except Exception:
                appData = None
        else:
            home = os.getenv('HOME') or os.path.expanduser('~')
            appData = home

        if not appData:
            appData = os.path.expanduser('~')

        mse_settings_dir = os.path.join(appData, 'mse_settings')

        if not self.read_only and not getattr(SettingsModel, '_migrated', False):
            SettingsModel._migrated = True
            
            if not os.path.exists(mse_settings_dir):
                try:
                    os.makedirs(mse_settings_dir)
                except Exception:
                    pass
            
            files_to_move = [
                'pw_scriptEditor_pref.json',
                'pw_scriptEditor_snippets.json',
                'pw_scriptEditor_themes.json',
                'pw_scriptEditor_session.json',
                'pw_scriptEditor_session_backup.json'
            ]
            folders_to_move = [
                'mse_sessions'
            ]
            
            for f in files_to_move:
                old_path = os.path.join(appData, f)
                new_path = os.path.join(mse_settings_dir, f)
                if os.path.exists(old_path) and not os.path.exists(new_path):
                    try:
                        shutil.move(old_path, new_path)
                    except Exception:
                        pass
            
            for folder in folders_to_move:
                old_path = os.path.join(appData, folder)
                new_path = os.path.join(mse_settings_dir, folder)
                if os.path.exists(old_path) and not os.path.exists(new_path):
                    try:
                        shutil.move(old_path, new_path)
                    except Exception:
                        pass

        return mse_settings_dir

    def _get_settings_file_path(self):
        path = os.path.normpath(os.path.join(self._get_user_pref_folder(), self.settings_filename)).replace('\\','/')
        if self.create_if_missing and not os.path.exists(path):
            write_json(path, self.get_defaults())
        return path

    def _sanitize_font_weights(self, data):
        try:
            normal_weight = int(getattr(QFont, 'Normal', getattr(QFont.Weight, 'Normal', 50)))
        except Exception:
            normal_weight = 50

        def convert_weight(w):
            if w in (-1, 1, 1.0):
                return w
            if normal_weight == 400:
                if w <= 99:
                    if w <= 25:
                        return 300
                    if w <= 50:
                        return 400
                    if w <= 63:
                        return 600
                    if w <= 75:
                        return 700
                    return 900
            elif normal_weight == 50:
                if w > 99:
                    if w <= 300:
                        return 25
                    if w <= 500:
                        return 50
                    if w <= 600:
                        return 63
                    if w <= 700:
                        return 75
                    return 87
            return w

        def traverse(obj):
            if isinstance(obj, dict):
                if 'weight' in obj and isinstance(obj['weight'], int):
                    obj['weight'] = convert_weight(obj['weight'])
                for v in obj.values():
                    traverse(v)
            elif isinstance(obj, list):
                for v in obj:
                    traverse(v)

        traverse(data)

    def _get_cache(self):
        if self.settings_dir is not None:
            return self._directory_caches.get((type(self), self.path))
        return type(self)._cached_settings

    def _set_cache(self, data):
        if self.settings_dir is not None:
            self._directory_caches[type(self), self.path] = data
        else:
            type(self)._cached_settings = data

    def _fallback_data(self):
        if self.fallback_settings is not None:
            return self.fallback_settings.copy()
        return self.get_defaults()

    def _read_json_file(self, fallback=_USE_DEFAULT_FALLBACK):
        if os.path.exists(self.path) and os.path.isfile(self.path):
            try:
                data = read_json(self.path)
                if self.sanitize_font_weights:
                    self._sanitize_font_weights(data)
                return data
            except Exception:
                pass
        return self._fallback_data() if fallback is _USE_DEFAULT_FALLBACK else fallback

    def _write_json_file(self, data):
        write_json(self.path, data)

    def read_settings_from_disk(self):
        return self._read_json_file()

    def read_settings(self):
        cached = self._get_cache()
        if cached is not None:
            self._base_settings = deepcopy(cached)
            return cached
        data = self.read_settings_from_disk()
        self._set_cache(data)
        self._base_settings = deepcopy(data)
        return data

    def write_settings(self, data):
        if self.read_only:
            raise OSError('Settings model is read-only')
        with locked_json(self.path):
            base = self._base_settings
            if base is None:
                base = self.read_settings_from_disk()
            merged = self._merge_settings(
                base,
                data,
                self.read_settings_from_disk(),
            )
            self._write_json_file(merged)
        self._set_cache(merged)
        self._base_settings = deepcopy(merged)

    @classmethod
    def _merge_settings(cls, base, local, remote):
        if not all(isinstance(value, dict) for value in (base, local, remote)):
            return deepcopy(local if local != base else remote)
        merged = {}
        for key in set(base) | set(local) | set(remote):
            if key not in local:
                if key not in base and key in remote:
                    merged[key] = deepcopy(remote[key])
                continue
            if key not in base:
                merged[key] = deepcopy(local[key])
            elif key not in remote:
                merged[key] = deepcopy(local[key])
            else:
                merged[key] = cls._merge_settings(
                    base[key], local[key], remote[key]
                )
        return merged

    @staticmethod
    def get_defaults():
        return dict(geometry=None,
                    outFontSize=8,
                    wrap=True,
                    out_wrap=True,
                    echo_execute=True,
                    clear_execute=False,
                    always_ontop=False,
                    high_dpi_scaling=False,
                    show_whitespace=True,
                    highlight_all_occurrences=True,
                    font={"family": "monospace", "pointSize": 12, "weight": 1, "italic": False},
                    recent_files=[],
                    recent_commands=[],
                    randomize_custom_at_startup=False,
                    startup_script_enabled=False,
                    startup_script_mode="file",
                    startup_script_path="",
                    startup_script_code="",
                    quick_tab_switching=True,
                    auto_close_delimiters=True,
                    diff_tool_path=""
                    )


class SnippetsModel(SettingsModel):
    settings_filename = 'pw_scriptEditor_snippets.json'
    _cached_settings = None
    fallback_settings = {'snippets': {}}
    sanitize_font_weights = False
    create_if_missing = False

    # Snippets persisted by older releases use implicit top-level imports
    # ("from vendor.Qt...", "from icons import ...") that only resolved when
    # the package directory was on sys.path. Those names are gone in most
    # launch modes, so rewrite persisted snippet text to fully qualified
    # imports once, on read. The regexes are idempotent: the produced text
    # can never match again (lookarounds guard the bare "import x" form).
    _LEGACY_IMPORT_REWRITES = (
        (re.compile(r'\bfrom (vendor|core|widgets|presenters|style|docs)\.'),
         r'from multi_script_editor.\1.'),
        (re.compile(r'\bfrom (icons|managers|scriptEditor) import'),
         r'from multi_script_editor.\1 import'),
        (re.compile(r'(?<!multi_script_editor )\bimport (vendor|icons|managers|scriptEditor)\b'),
         r'from multi_script_editor import \1'),
    )

    @classmethod
    def migrate_legacy_imports(cls, snippets):
        """Rewrite deprecated top-level imports inside snippet text.

        Returns a (snippets, changed) tuple; input is never mutated.
        """
        changed = False
        migrated = {}
        for name, body in snippets.items():
            if isinstance(body, str):
                for pattern, replacement in cls._LEGACY_IMPORT_REWRITES:
                    new_body = pattern.sub(replacement, body)
                    if new_body != body:
                        body = new_body
                        changed = True
            migrated[name] = body
        return migrated, changed

    def read_settings(self):
        data = self.read_settings_from_disk()
        self._base_settings = deepcopy(data)
        if isinstance(data.get('snippets'), dict):
            migrated, changed = self.migrate_legacy_imports(data['snippets'])
            if changed:
                data['snippets'] = migrated
                if not self.read_only:
                    # Persist the migration so the file converges to the
                    # current defaults (e.g. "Qt: Basic Window" is no longer
                    # seen as a user customization by the default filter).
                    self.write_settings(data)
        return data

    @staticmethod
    def get_defaults():
        return dict(
            snippets={
                # "Python: Main block": 'if __name__ == "__main__":\n    # Main code here\n    pass',
                # "Python: Class Template": "class MyClass(object):\n    def __init__(self):\n        super(MyClass, self).__init__()\n        pass",
                "Qt: Basic Window": 'from multi_script_editor.vendor.Qt.QtWidgets import QMainWindow\n\n\nclass MyWindow(QMainWindow):\n    def __init__(self, parent=None):\n        super(MyWindow, self).__init__(parent)\n        self.setWindowTitle("My UI")\n        self.resize(400, 300)\n\n\nif __name__ == "__main__":\n    win = MyWindow(self_main)\n    win.show()',
            }
        )

class FileStateModel(SettingsModel):
    settings_filename = 'pw_scriptEditor_file_states.json'
    fallback_settings = {}
    sanitize_font_weights = False
    create_if_missing = False

    def migrate_file_state(self, path, bookmarks, folds):
        key = os.path.normcase(os.path.abspath(os.fspath(path)))
        with locked_json(self.path):
            data = self.read_settings_from_disk()
            if key not in data:
                data[key] = {'bookmarks': bookmarks, 'folds': folds}
                self._write_json_file(data)

    def read_file_state(self, path):
        key = os.path.normcase(os.path.abspath(os.fspath(path)))
        state = self.read_settings_from_disk().get(key)
        self._file_state_base = deepcopy(state or {'bookmarks': '', 'folds': ''})
        return state

    def write_file_state(self, path, bookmarks, folds):
        key = os.path.normcase(os.path.abspath(os.fspath(path)))
        with locked_json(self.path):
            data = self.read_settings_from_disk()
            local = {'bookmarks': bookmarks, 'folds': folds}
            base = getattr(self, '_file_state_base', {})
            data[key] = self._merge_settings(base, local, data.get(key, {}))
            self._write_json_file(data)
        self._file_state_base = deepcopy(local)


class ThemesModel(SettingsModel):
    settings_filename = 'pw_scriptEditor_themes.json'
    _cached_settings = None

    def read_settings(self):
        if self._get_cache() is not None:
            self._base_settings = deepcopy(self._get_cache())
            return self._get_cache()
        data = self._read_json_file(fallback=_READ_FAILED)
        if data is not _READ_FAILED:
            self._set_cache(data)
            self._base_settings = deepcopy(data)
            return self._get_cache()

        # Migration from pw_scriptEditor_pref.json
        pref_model = SettingsModel(settings_dir=self.settings_dir)
        pref_settings = pref_model.read_settings()
        if 'colors' in pref_settings:
            data = {'colors': pref_settings['colors']}
            self.write_settings(data)
            self._set_cache(data)
            return data
            
        return self.get_defaults()

    @staticmethod
    def get_defaults():
        return dict(colors={})


class ClipboardModel(SettingsModel):
    settings_filename = 'pw_scriptEditor_clipboard.json'
    _cached_settings = None
    fallback_settings = {'history': []}
    sanitize_font_weights = False
    create_if_missing = False

    @staticmethod
    def get_defaults():
        return dict(history=[])

