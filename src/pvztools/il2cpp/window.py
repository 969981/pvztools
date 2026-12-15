"""Unity 游戏窗口定位与坐标换算。

Unity 播放器窗口统一是 ``UnityWndClass``，所以按窗口类找是跨 Unity 游戏
通用的（不只 Replanted）。SendInput 模拟输入要求窗口在前台，坐标也要先
换到客户区，故这两件事收在一起。
"""

from __future__ import annotations

import ctypes as _C
from ctypes import wintypes as _W
from typing import List, Optional, Tuple

__all__ = ["UNITY_WND_CLASS", "find_windows", "find_window_of_pid",
           "client_size", "client_to_screen", "is_foreground",
           "bring_to_foreground"]

UNITY_WND_CLASS = "UnityWndClass"

_user32 = _C.WinDLL("user32", use_last_error=True)
_user32.GetClientRect.argtypes = [_W.HWND, _C.POINTER(_W.RECT)]
_user32.ClientToScreen.argtypes = [_W.HWND, _C.POINTER(_W.POINT)]
_user32.GetForegroundWindow.restype = _W.HWND
_user32.SetForegroundWindow.argtypes = [_W.HWND]
_user32.ShowWindow.argtypes = [_W.HWND, _C.c_int]
_user32.IsIconic.argtypes = [_W.HWND]
_user32.GetWindowThreadProcessId.argtypes = [_W.HWND, _C.POINTER(_W.DWORD)]

_SW_RESTORE = 9


def find_windows(cls: str = UNITY_WND_CLASS) -> List[Tuple[int, int, str]]:
    """返回 ``[(hwnd, pid, 标题), ...]``，只含可见窗口。"""
    out: List[Tuple[int, int, str]] = []

    @_C.WINFUNCTYPE(_W.BOOL, _W.HWND, _W.LPARAM)
    def _cb(hwnd, _lp):
        if not _user32.IsWindowVisible(hwnd):
            return True
        buf = _C.create_unicode_buffer(256)
        _user32.GetClassNameW(hwnd, buf, 256)
        if cls and buf.value != cls:
            return True
        pid = _W.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, _C.byref(pid))
        title = _C.create_unicode_buffer(256)
        _user32.GetWindowTextW(hwnd, title, 256)
        out.append((int(hwnd), int(pid.value), title.value))
        return True

    _user32.EnumWindows(_cb, 0)
    return out


def find_window_of_pid(pid: int, cls: str = UNITY_WND_CLASS) -> Optional[int]:
    """找某个进程的 Unity 窗口句柄。"""
    for hwnd, wpid, _title in find_windows(cls):
        if wpid == int(pid):
            return hwnd
    return None


def client_size(hwnd: int) -> Optional[Tuple[int, int]]:
    r = _W.RECT()
    if not _user32.GetClientRect(_W.HWND(hwnd), _C.byref(r)):
        return None
    return (r.right - r.left, r.bottom - r.top)


def client_to_screen(hwnd: int, x: float, y: float) -> Tuple[int, int]:
    pt = _W.POINT(int(round(x)), int(round(y)))
    _user32.ClientToScreen(_W.HWND(hwnd), _C.byref(pt))
    return (pt.x, pt.y)


def is_foreground(hwnd: int) -> bool:
    return int(_user32.GetForegroundWindow() or 0) == int(hwnd)


def bring_to_foreground(hwnd: int, settle: float = 0.25) -> bool:
    """把游戏窗口带到前台（SendInput 需要）。最小化则先还原。"""
    import time

    if is_foreground(hwnd):
        return True
    try:
        if _user32.IsIconic(_W.HWND(hwnd)):
            _user32.ShowWindow(_W.HWND(hwnd), _SW_RESTORE)
        _user32.SetForegroundWindow(_W.HWND(hwnd))
    except Exception:  # noqa: BLE001
        return False
    time.sleep(max(0.0, settle))
    return is_foreground(hwnd)
