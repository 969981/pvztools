"""Unity 窗口助手测试（不依赖游戏在跑）。"""

from __future__ import annotations

import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

from pvztools.il2cpp import window as W


def test_unity_class_constant():
    assert W.UNITY_WND_CLASS == "UnityWndClass"


def test_find_windows_returns_tuples():
    """无论有没有 Unity 游戏在跑，都要返回规整结构、不抛异常。"""
    wins = W.find_windows()
    assert isinstance(wins, list)
    for hwnd, pid, title in wins:
        assert isinstance(hwnd, int) and hwnd > 0
        assert isinstance(pid, int) and pid > 0
        assert isinstance(title, str)


def test_find_windows_bogus_class_is_empty():
    assert W.find_windows("NoSuchWindowClass_zzz") == []


def test_find_window_of_pid_missing():
    assert W.find_window_of_pid(0xFFFFFF) is None


def test_client_size_bad_hwnd():
    assert W.client_size(0) is None


def test_is_foreground_bad_hwnd():
    assert W.is_foreground(0) is False


def test_client_to_screen_shape():
    """对无效句柄也应返回二元组（Win32 原样返回坐标）。"""
    pt = W.client_to_screen(0, 10, 20)
    assert isinstance(pt, tuple) and len(pt) == 2
