import ctypes
import os
import sys

import bpy

from multi_script_editor.scriptEditor import _configure_standalone_high_dpi, create_editor_instance
from multi_script_editor.icons import icons
from multi_script_editor.vendor.Qt.QtCore import QEvent, QFileInfo, QObject
from multi_script_editor.vendor.Qt.QtGui import QIcon
from multi_script_editor.vendor.Qt.QtWidgets import QApplication, QFileIconProvider


_blender_app = None
_blender_window = None
_QT_EVENT_INTERVAL = 0.01

_GW_OWNER = 4
_GWLP_HWNDPARENT = -8
_BLENDER_WIN32_CLASS = 'GHOST_WindowClass'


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


def _get_qt_platform_name():
    try:
        return (QApplication.platformName() or '').lower()
    except Exception:
        return ''


def _get_window_id(window):
    if window is None or not hasattr(window, 'winId'):
        return 0
    try:
        win_id = window.winId()
        return int(win_id) if win_id else 0
    except Exception:
        return 0


def _find_blender_hwnd_win32(user32, pid, exclude_hwnd):
    win_func_type = getattr(ctypes, 'WINFUNCTYPE', ctypes.CFUNCTYPE)
    enum_proc_type = win_func_type(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)

    user32.EnumWindows.argtypes = [enum_proc_type, ctypes.c_void_p]
    user32.EnumWindows.restype = ctypes.c_int
    user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    user32.IsWindowVisible.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_ulong),
    ]
    user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
    user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.GetWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    user32.GetWindow.restype = ctypes.c_void_p

    candidates = []
    class_buf = ctypes.create_unicode_buffer(256)

    def _enum_callback(hwnd, _lparam):
        if not hwnd or int(hwnd) == exclude_hwnd:
            return 1
        if not user32.IsWindowVisible(hwnd):
            return 1
        win_pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
        if int(win_pid.value) != pid:
            return 1
        length = user32.GetClassNameW(hwnd, class_buf, len(class_buf))
        if length <= 0 or class_buf.value != _BLENDER_WIN32_CLASS:
            return 1
        candidates.append(int(hwnd))
        return 1

    enum_cb = enum_proc_type(_enum_callback)
    user32.EnumWindows(enum_cb, 0)

    if not candidates:
        return 0

    fg_hwnd = user32.GetForegroundWindow()
    if fg_hwnd and int(fg_hwnd) in candidates:
        return int(fg_hwnd)

    for hwnd in candidates:
        if not user32.GetWindow(hwnd, _GW_OWNER):
            return hwnd

    return candidates[0]


def _parent_window_win32(qt_hwnd):
    user32 = ctypes.windll.user32
    blender_hwnd = _find_blender_hwnd_win32(user32, os.getpid(), qt_hwnd)
    if not blender_hwnd:
        return False

    if ctypes.sizeof(ctypes.c_void_p) == 8 and hasattr(user32, 'SetWindowLongPtrW'):
        setter = user32.SetWindowLongPtrW
        setter.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        setter.restype = ctypes.c_void_p
    else:
        setter = user32.SetWindowLongW
        setter.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
        setter.restype = ctypes.c_long

    setter(qt_hwnd, _GWLP_HWNDPARENT, blender_hwnd)
    return True


def _get_x11_property_ulongs(x11, display, window_xid, atom, max_items=4096):
    actual_type = ctypes.c_ulong(0)
    actual_format = ctypes.c_int(0)
    nitems = ctypes.c_ulong(0)
    bytes_after = ctypes.c_ulong(0)
    prop_ptr = ctypes.c_void_p()

    status = x11.XGetWindowProperty(
        display,
        window_xid,
        atom,
        0,
        max_items,
        0,
        0,  # AnyPropertyType
        ctypes.byref(actual_type),
        ctypes.byref(actual_format),
        ctypes.byref(nitems),
        ctypes.byref(bytes_after),
        ctypes.byref(prop_ptr),
    )
    try:
        if status != 0 or actual_format.value != 32 or nitems.value == 0 or not prop_ptr.value:
            return []
        arr = ctypes.cast(prop_ptr, ctypes.POINTER(ctypes.c_ulong))
        return [int(arr[i]) for i in range(int(nitems.value))]
    finally:
        if prop_ptr.value:
            x11.XFree(prop_ptr)


def _find_blender_xid_x11(x11, display, pid, exclude_xid):
    root = x11.XDefaultRootWindow(display)
    atom_client_list = x11.XInternAtom(display, b'_NET_CLIENT_LIST', 0)
    atom_active_window = x11.XInternAtom(display, b'_NET_ACTIVE_WINDOW', 0)
    atom_wm_pid = x11.XInternAtom(display, b'_NET_WM_PID', 0)

    client_xids = _get_x11_property_ulongs(x11, display, root, atom_client_list)
    matched = []
    for xid in client_xids:
        if not xid or xid == exclude_xid:
            continue
        pids = _get_x11_property_ulongs(x11, display, xid, atom_wm_pid, max_items=1)
        if pids and pids[0] == pid:
            matched.append(xid)

    if not matched:
        return 0

    active_xids = _get_x11_property_ulongs(x11, display, root, atom_active_window, max_items=1)
    if active_xids and active_xids[0] in matched:
        return active_xids[0]

    return matched[0]


def _parent_window_x11(qt_xid):
    x11 = ctypes.CDLL('libX11.so.6')
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    x11.XCloseDisplay.restype = ctypes.c_int
    x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x11.XDefaultRootWindow.restype = ctypes.c_ulong
    x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    x11.XInternAtom.restype = ctypes.c_ulong
    x11.XGetWindowProperty.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_long,
        ctypes.c_long,
        ctypes.c_int,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    x11.XGetWindowProperty.restype = ctypes.c_int
    x11.XFree.argtypes = [ctypes.c_void_p]
    x11.XFree.restype = ctypes.c_int
    x11.XSetTransientForHint.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong]
    x11.XSetTransientForHint.restype = ctypes.c_int
    x11.XFlush.argtypes = [ctypes.c_void_p]
    x11.XFlush.restype = ctypes.c_int

    display = x11.XOpenDisplay(None)
    if not display:
        return False

    try:
        blender_xid = _find_blender_xid_x11(x11, display, os.getpid(), qt_xid)
        if not blender_xid:
            return False
        x11.XSetTransientForHint(display, qt_xid, blender_xid)
        x11.XFlush(display)
        return True
    finally:
        x11.XCloseDisplay(display)


def parent_window_to_blender(window):
    """Attach the Qt window as a child/transient of Blender's main window."""
    qt_win_id = _get_window_id(window)
    if not qt_win_id:
        return False

    qt_platform = _get_qt_platform_name()
    try:
        if sys.platform == 'win32' and qt_platform == 'windows':
            return _parent_window_win32(qt_win_id)
        if sys.platform.startswith('linux') and qt_platform == 'xcb':
            return _parent_window_x11(qt_win_id)
    except Exception:
        return False

    return False


class _BlenderParentEventFilter(QObject):
    """Re-apply native Blender window parenting on show and winId changes."""

    def __init__(self, window):
        super(_BlenderParentEventFilter, self).__init__(window)
        self._window = window

    def eventFilter(self, watched, event):
        if watched is self._window and event.type() in (QEvent.Show, QEvent.WinIdChange):
            parent_window_to_blender(self._window)
        return super(_BlenderParentEventFilter, self).eventFilter(watched, event)


def _install_parent_event_filter(window):
    if not isinstance(window, QObject):
        return None
    existing = getattr(window, '_blender_parent_event_filter', None)
    if existing is not None:
        return existing
    event_filter = _BlenderParentEventFilter(window)
    window._blender_parent_event_filter = event_filter
    window.installEventFilter(event_filter)
    return event_filter


def show():
    global _blender_app, _blender_window

    if QApplication.instance() is None:
        _configure_standalone_high_dpi()
    _blender_app = QApplication.instance() or QApplication([])
    if _blender_app.windowIcon().isNull():
        blender_icon = _get_blender_icon()
        if blender_icon and not blender_icon.isNull():
            _blender_app.setWindowIcon(blender_icon)
    if _blender_window is None:
        _blender_window = create_editor_instance()

    _blender_window.show()
    _install_parent_event_filter(_blender_window)
    parent_window_to_blender(_blender_window)
    _blender_window.raise_()
    _blender_window.activateWindow()

    if not bpy.app.timers.is_registered(_process_qt_events):
        bpy.app.timers.register(
            _process_qt_events,
            first_interval=0.0,
            persistent=True,
        )

    return _blender_window
