import os
import sys

import bpy

from multi_script_editor import scriptEditor
from multi_script_editor.icons import icons
from multi_script_editor.vendor.Qt.QtCore import QFileInfo
from multi_script_editor.vendor.Qt.QtGui import QIcon
from multi_script_editor.vendor.Qt.QtWidgets import QApplication, QFileIconProvider


_blender_app = None
_blender_window = None
_QT_EVENT_INTERVAL = 0.01


def _process_qt_events():
    if _blender_app is None:
        return None

    _blender_app.processEvents()
    if _blender_window is not None and _blender_window.isVisible():
        return _QT_EVENT_INTERVAL
    return None


def _get_blender_icon():
    binary_path = getattr(getattr(bpy, 'app', None), 'binary_path', '')
    if binary_path and os.path.exists(binary_path) and sys.platform in ('win32', 'darwin'):
        try:
            icon = QFileIconProvider().icon(QFileInfo(binary_path))
            if not icon.isNull():
                return icon
        except Exception:
            pass
    theme_icon = QIcon.fromTheme('blender')
    if not theme_icon.isNull():
        return theme_icon
    return QIcon(icons['blender'])


def show():
    global _blender_app, _blender_window

    if QApplication.instance() is None:
        scriptEditor._configure_standalone_high_dpi()
    _blender_app = QApplication.instance() or QApplication([])
    if _blender_app.windowIcon().isNull():
        blender_icon = _get_blender_icon()
        if blender_icon and not blender_icon.isNull():
            _blender_app.setWindowIcon(blender_icon)
    if _blender_window is None:
        _blender_window = scriptEditor.create_editor_instance()

    _blender_window.show()
    _blender_window.raise_()
    _blender_window.activateWindow()

    if not bpy.app.timers.is_registered(_process_qt_events):
        bpy.app.timers.register(
            _process_qt_events,
            first_interval=0.0,
            persistent=True,
        )

    return _blender_window
