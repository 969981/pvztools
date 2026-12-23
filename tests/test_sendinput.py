"""SendInput 硬件模拟输入的纯逻辑测试（不实际点击）。"""

from __future__ import annotations

import ctypes
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

from pvztools._win import sendinput as si


def test_struct_sizes_match_win32_abi():
    """结构体尺寸错了 SendInput 会静默失败（返回 0 且无报错）。"""
    is64 = ctypes.sizeof(ctypes.c_void_p) == 8
    assert ctypes.sizeof(si._MOUSEINPUT) == (32 if is64 else 24)
    assert ctypes.sizeof(si._INPUT) == (40 if is64 else 28)


def test_available():
    assert si.available() is True


def test_normalization_corners():
    u = ctypes.windll.user32
    vx = u.GetSystemMetrics(si._SM_XVIRTUALSCREEN)
    vy = u.GetSystemMetrics(si._SM_YVIRTUALSCREEN)
    vw = u.GetSystemMetrics(si._SM_CXVIRTUALSCREEN)
    vh = u.GetSystemMetrics(si._SM_CYVIRTUALSCREEN)
    assert si.screen_to_normalized(vx, vy) == (0, 0)
    assert si.screen_to_normalized(vx + vw - 1, vy + vh - 1) == (65535, 65535)


def test_normalization_is_monotonic_and_clamped():
    a = si.screen_to_normalized(100, 100)
    b = si.screen_to_normalized(200, 200)
    assert b[0] > a[0] and b[1] > a[1]
    # 越界要夹住，不能溢出
    lo = si.screen_to_normalized(-99999, -99999)
    hi = si.screen_to_normalized(999999, 999999)
    assert lo == (0, 0) and hi == (65535, 65535)


def test_cursor_pos_returns_pair():
    p = si.cursor_pos()
    assert p is not None and len(p) == 2
    assert all(isinstance(v, int) for v in p)


def test_click_at_is_noop_without_platform(monkeypatch):
    """非 Windows 时安全返回 False，不抛异常。"""
    monkeypatch.setattr(si, "available", lambda: False)
    assert si.click_at(10, 10) is False
