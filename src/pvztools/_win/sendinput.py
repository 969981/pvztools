"""OS 级硬件模拟输入（``SendInput``）。

与 ``pvztools._win.user32`` 的 ``PostMessage`` 键控不同：那种是往窗口消息
队列投递，只有自己读消息循环的程序（原版 SexyApp）才吃；``SendInput``
注入的是**系统输入流**，任何程序都吃 —— 包括 Unity、DirectX 独占全屏、
以及忽略 PostMessage 的引擎。

代价：需要目标窗口在前台，且会真的移动用户的鼠标（本模块默认用完把光标
移回原位）。仅 Windows。
"""

from __future__ import annotations

import ctypes as _C
import time
from ctypes import wintypes as _W
from typing import Optional, Tuple

__all__ = [
    "ensure_dpi_aware", "available", "cursor_pos", "set_cursor_pos", "move_to", "click_at",
    "screen_to_normalized", "client_to_screen",
]

_user32 = _C.WinDLL("user32", use_last_error=True)

_INPUT_MOUSE = 0
_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_ABSOLUTE = 0x8000
_MOUSEEVENTF_VIRTUALDESK = 0x4000

_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79

_ULONG_PTR = _C.c_size_t


class _MOUSEINPUT(_C.Structure):
    _fields_ = [("dx", _C.c_long), ("dy", _C.c_long), ("mouseData", _W.DWORD),
                ("dwFlags", _W.DWORD), ("time", _W.DWORD),
                ("dwExtraInfo", _ULONG_PTR)]


class _KEYBDINPUT(_C.Structure):
    _fields_ = [("wVk", _W.WORD), ("wScan", _W.WORD), ("dwFlags", _W.DWORD),
                ("time", _W.DWORD), ("dwExtraInfo", _ULONG_PTR)]


class _HARDWAREINPUT(_C.Structure):
    _fields_ = [("uMsg", _W.DWORD), ("wParamL", _W.WORD), ("wParamH", _W.WORD)]


class _INPUTUNION(_C.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(_C.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", _W.DWORD), ("u", _INPUTUNION)]


_user32.SendInput.restype = _W.UINT
_user32.SendInput.argtypes = [_W.UINT, _C.POINTER(_INPUT), _C.c_int]
_user32.GetCursorPos.argtypes = [_C.POINTER(_W.POINT)]
_user32.SetCursorPos.argtypes = [_C.c_int, _C.c_int]
_user32.GetSystemMetrics.argtypes = [_C.c_int]
_user32.GetSystemMetrics.restype = _C.c_int
_user32.ClientToScreen.argtypes = [_W.HWND, _C.POINTER(_W.POINT)]


_dpi_aware = False


def ensure_dpi_aware() -> bool:
    """让本进程 per-monitor DPI 感知（幂等）。

    **必须在任何坐标查询之前调用。** 否则在缩放 != 100% 的机器上，
    ``GetClientRect`` / ``GetSystemMetrics`` 返回的是被虚拟化的逻辑像素，
    而 ``SendInput`` 的落点是物理像素——两者差一个缩放倍数，点击会系统性
    偏移（在 125% 缩放上实测偏 1.25 倍，点击全部落空）。

    注意：这是**进程级**设置，会影响同进程内其它按逻辑像素工作的代码。
    """
    global _dpi_aware
    if _dpi_aware or not available():
        return _dpi_aware
    try:
        _user32.SetProcessDpiAwarenessContext.argtypes = [_C.c_void_p]
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
        if _user32.SetProcessDpiAwarenessContext(_C.c_void_p(-4)):
            _dpi_aware = True
    except Exception:  # noqa: BLE001 - 老系统没有这个 API
        pass
    if not _dpi_aware:
        try:
            _C.WinDLL("shcore").SetProcessDpiAwareness(2)  # PER_MONITOR_AWARE
            _dpi_aware = True
        except Exception:  # noqa: BLE001
            pass
    return _dpi_aware


def available() -> bool:
    import sys
    return sys.platform == "win32"


def cursor_pos() -> Optional[Tuple[int, int]]:
    pt = _W.POINT()
    if _user32.GetCursorPos(_C.byref(pt)):
        return (pt.x, pt.y)
    return None


def set_cursor_pos(x: int, y: int) -> bool:
    return bool(_user32.SetCursorPos(int(x), int(y)))


def client_to_screen(hwnd: int, x: int, y: int) -> Tuple[int, int]:
    """窗口客户区坐标 -> 屏幕坐标。"""
    pt = _W.POINT(int(x), int(y))
    _user32.ClientToScreen(_W.HWND(hwnd), _C.byref(pt))
    return (pt.x, pt.y)


def screen_to_normalized(x: int, y: int) -> Tuple[int, int]:
    """屏幕像素 -> SendInput 绝对坐标（跨全部显示器归一化到 0..65535）。"""
    vx = _user32.GetSystemMetrics(_SM_XVIRTUALSCREEN)
    vy = _user32.GetSystemMetrics(_SM_YVIRTUALSCREEN)
    vw = _user32.GetSystemMetrics(_SM_CXVIRTUALSCREEN) or 1
    vh = _user32.GetSystemMetrics(_SM_CYVIRTUALSCREEN) or 1
    nx = int(round((int(x) - vx) * 65535.0 / (vw - 1 if vw > 1 else 1)))
    ny = int(round((int(y) - vy) * 65535.0 / (vh - 1 if vh > 1 else 1)))
    return (max(0, min(65535, nx)), max(0, min(65535, ny)))


_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_SCANCODE = 0x0008
_KEYEVENTF_EXTENDEDKEY = 0x0001

#: 常用虚拟键
VK = {
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "enter": 0x0D, "space": 0x20, "esc": 0x1B, "tab": 0x09,
}
#: 对应扫描码（走扫描码更接近真实硬件，某些引擎只认这个）
SC = {
    "left": 0x4B, "up": 0x48, "right": 0x4D, "down": 0x50,
    "enter": 0x1C, "space": 0x39, "esc": 0x01, "tab": 0x0F,
}
_EXTENDED = frozenset({"left", "up", "right", "down"})


def _key(vk: int, scan: int, up: bool, use_scan: bool, extended: bool) -> _INPUT:
    flags = 0
    if up:
        flags |= _KEYEVENTF_KEYUP
    if use_scan:
        flags |= _KEYEVENTF_SCANCODE
        if extended:
            flags |= _KEYEVENTF_EXTENDEDKEY
    inp = _INPUT()
    inp.type = _INPUT_KEYBOARD
    inp.ki = _KEYBDINPUT(wVk=0 if use_scan else vk, wScan=scan if use_scan else 0,
                         dwFlags=flags, time=0, dwExtraInfo=0)
    return inp


def press_key(name: str, *, hold: float = 0.05, scancode: bool = True) -> bool:
    """按一下键（默认走扫描码，更接近真实键盘）。``name`` 见 :data:`VK`。"""
    if not available():
        return False
    vk, sc = VK.get(name), SC.get(name)
    if vk is None:
        return False
    ext = name in _EXTENDED
    ok = _send(_key(vk, sc, False, scancode, ext)) == 1
    time.sleep(max(0.0, hold))
    return _send(_key(vk, sc, True, scancode, ext)) == 1 and ok


def _send(*inputs: _INPUT) -> int:
    n = len(inputs)
    arr = (_INPUT * n)(*inputs)
    return int(_user32.SendInput(n, arr, _C.sizeof(_INPUT)))


def _mouse(flags: int, nx: int = 0, ny: int = 0) -> _INPUT:
    inp = _INPUT()
    inp.type = _INPUT_MOUSE
    inp.mi = _MOUSEINPUT(dx=nx, dy=ny, mouseData=0, dwFlags=flags, time=0,
                         dwExtraInfo=0)
    return inp


def move_to(x: int, y: int) -> bool:
    """把光标移到屏幕坐标（走系统输入流，游戏能感知移动）。"""
    nx, ny = screen_to_normalized(x, y)
    flags = _MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK
    return _send(_mouse(flags, nx, ny)) == 1


def click_at(x: int, y: int, *, button: str = "left", settle: float = 0.12,
             hold: float = 0.06, restore: bool = True, batched: bool = False) -> bool:
    """在屏幕坐标点一下。

    默认分三步发（移动 → 停 ``settle`` → 按下 → 停 ``hold`` → 抬起），让游戏
    有帧去处理悬停。``batched=True`` 时把移动+按下+抬起**打包成一次
    SendInput**，并且每个事件都带绝对坐标——有些走 Raw Input 的引擎只认这种
    形式。``restore`` 时点完把光标移回原位。目标窗口需在前台。
    """
    if not available():
        return False
    origin = cursor_pos() if restore else None
    down, up = ((_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP)
                if button == "left"
                else (_MOUSEEVENTF_RIGHTDOWN, _MOUSEEVENTF_RIGHTUP))
    nx, ny = screen_to_normalized(x, y)
    abs_move = _MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK
    if batched:
        ok = _send(
            _mouse(abs_move, nx, ny),
            _mouse(abs_move | down, nx, ny),
            _mouse(abs_move | up, nx, ny),
        ) == 3
    else:
        if not move_to(x, y):
            return False
        time.sleep(max(0.0, settle))       # 让游戏收到移动、更新悬停
        ok = _send(_mouse(abs_move | down, nx, ny)) == 1
        time.sleep(max(0.0, hold))
        ok = _send(_mouse(abs_move | up, nx, ny)) == 1 and ok
    if origin:
        time.sleep(0.01)
        set_cursor_pos(*origin)
    return ok
