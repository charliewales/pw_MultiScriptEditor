import importlib.abc
import importlib.util
import os
import sys
import warnings

from ._version import __version__ as __version__

# Set preferred binding
if not os.environ.get("QT_PREFERRED_BINDING"):
    os.environ["QT_PREFERRED_BINDING"] = os.pathsep.join(
        ["PySide2", "PySide6", "PyQt5"]
    )

root = os.path.dirname(__file__)
vendor_path = os.path.join(root, 'vendor')
if vendor_path not in sys.path:
    sys.path.insert(0, vendor_path)


# Backwards-compatibility for user code written against the pre-2.x layout.
# Older MSE releases appended the package directory itself to sys.path, which
# made submodules importable as top-level names (``import icons``,
# ``from vendor.Qt...``, ``from core...``). Saved snippets, sessions and DCC
# shelf scripts may still contain those imports, so resolve them to the real
# submodules (same module identity, works in every launch mode) and warn once
# per name. Set MSE_NO_LEGACY_IMPORTS=1 to disable; removal planned for a
# future major release.
_LEGACY_TOP_LEVEL_NAMES = frozenset(
    ('core', 'docs', 'icons', 'managers', 'presenters',
     'scriptEditor', 'style', 'vendor', 'widgets')
)


class _LegacyNameLoader(importlib.abc.Loader):
    """Exposes the real multi_script_editor submodule under the legacy name."""

    def __init__(self, real_name):
        self._real_name = real_name

    def create_module(self, spec):
        # Reuse the real module object instead of re-executing the source,
        # so aliased and fully-qualified imports share classes and state.
        module = importlib.import_module(self._real_name)
        sys.modules[spec.name] = module
        return module

    def exec_module(self, module):
        # Already executed by the real import.
        pass


class _LegacyNameFinder(importlib.abc.MetaPathFinder):
    def __init__(self):
        self._warned = set()

    def find_spec(self, fullname, path=None, target=None):
        root = fullname.partition('.')[0]
        if root not in _LEGACY_TOP_LEVEL_NAMES:
            return None
        if root not in self._warned:
            self._warned.add(root)
            warnings.warn(
                "'%s' is a legacy MSE import name; use 'multi_script_editor.%s' "
                "instead." % (root, root),
                DeprecationWarning,
                stacklevel=2,
            )
        real = 'multi_script_editor.' + fullname
        if fullname == 'vendor.Qt':
            # The vendored Qt.py shim is a module, not a package, so dotted
            # child imports (``import vendor.Qt.QtCore``) would fail the
            # "parent is not a package" check before reaching this finder.
            # An empty submodule search path lets every child resolve
            # through the alias loader, which reuses the real shim instance
            # and its injected QtCore/QtGui/... sys.modules entries.
            return importlib.util.spec_from_loader(
                fullname, _LegacyNameLoader(real), is_package=True
            )
        return importlib.util.spec_from_loader(fullname, _LegacyNameLoader(real))


if not os.environ.get('MSE_NO_LEGACY_IMPORTS') and not any(
        isinstance(finder, _LegacyNameFinder) for finder in sys.meta_path):
    sys.meta_path.insert(0, _LegacyNameFinder())


# BLENDER
def showBlender():
    """
    Launch Multi Script Editor in Blender.
    """
    from .managers import _blender

    return _blender.show()


# HOUDINI
def showHoudini(*args, **kwargs):
    """
    Launch Multi Script Editor in Houdini
    """
    from .managers import _houdini
    return _houdini.show(*args, **kwargs)


# MAYA
def showMaya(dock=False):
    """
    Launch Multi Script Editor in Maya
    """
    from .managers import _maya

    return _maya.show(dock)


# NUKE
def showNuke(panel=False):
    """
    Launch Multi Script Editor in Nuke
    """
    from .managers import _nuke

    return _nuke.show(panel)


def show(*args, **kwargs):
    from . import managers
    if managers.context == 'hou':
        return showHoudini(*args, **kwargs)
    elif managers.context == 'maya':
        # Maya's show takes 'dock' kwarg
        return showMaya(kwargs.get('dock', False))
    elif managers.context == 'nuke':
        # Nuke's show takes 'panel' kwarg
        return showNuke(kwargs.get('panel', False))
    elif managers.context == 'blender':
        return showBlender()

    from . import scriptEditor
    return scriptEditor.show()
