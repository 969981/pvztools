"""focus_window must never ShowWindow(SW_SHOW) a window that is already visible.

Windows replaces the nCmdShow of a process's first ``ShowWindow(…, SW_SHOW)`` by
``STARTUPINFO.wShowWindow`` when the process was launched with one.  A controller started
hidden (PowerShell ``Start-Process -WindowStyle Hidden``) therefore hid the *game* window
with the old unconditional SW_SHOW (2026-12-07: a take ran against an invisible window,
the screen capture stalled).  Reproduced outside the game on a throwaway window:
hidden launch + SW_SHOW -> hidden; hidden launch + SW_RESTORE -> still visible.
"""
import ctypes

import pytest

from pvztools._win import user32 as U


class FakeU:
    def __init__(self, *, iconic=False, visible=True, foreground=0x999):
        self.iconic, self.visible, self.foreground = iconic, visible, foreground
        self.calls = []

    def GetForegroundWindow(self):
        return self.foreground

    def GetWindowThreadProcessId(self, hwnd, _pid):
        return 0                                  # nothing to attach to

    def AttachThreadInput(self, *a):
        self.calls.append(("AttachThreadInput",) + a)
        return 1

    def IsIconic(self, hwnd):
        return self.iconic

    def IsWindowVisible(self, hwnd):
        return self.visible

    def ShowWindow(self, hwnd, cmd):
        self.calls.append(("ShowWindow", hwnd, cmd))
        if cmd == U.SW_RESTORE:
            self.iconic, self.visible = False, True
        return 1

    def ShowWindowAsync(self, hwnd, cmd):
        self.calls.append(("ShowWindowAsync", hwnd, cmd))
        self.visible = True
        return 1

    def SetForegroundWindow(self, hwnd):
        self.calls.append(("SetForegroundWindow", hwnd))
        self.foreground = hwnd
        return 1

    def BringWindowToTop(self, hwnd):
        self.calls.append(("BringWindowToTop", hwnd))
        return 1


@pytest.fixture
def fake(monkeypatch):
    if not hasattr(ctypes, "WinDLL"):
        pytest.skip("Windows only")

    def make(**kw):
        u = FakeU(**kw)
        monkeypatch.setattr(U, "_user32", lambda: u)
        return u
    return make


def names(u):
    return [c[0] for c in u.calls]


def test_visible_window_is_never_passed_to_showwindow(fake):
    u = fake(iconic=False, visible=True)
    assert U.focus_window(0x508E4) is True
    assert "ShowWindow" not in names(u) and "ShowWindowAsync" not in names(u)
    assert ("SetForegroundWindow", 0x508E4) in u.calls and ("BringWindowToTop", 0x508E4) in u.calls


def test_minimised_window_is_restored_with_sw_restore(fake):
    u = fake(iconic=True, visible=True)
    assert U.focus_window(0x508E4) is True
    assert ("ShowWindow", 0x508E4, U.SW_RESTORE) in u.calls
    assert not any(c[0] == "ShowWindow" and c[2] == U.SW_SHOW for c in u.calls)


def test_hidden_window_is_shown_from_its_own_thread(fake):
    u = fake(iconic=False, visible=False)
    assert U.focus_window(0x508E4) is True
    assert ("ShowWindowAsync", 0x508E4, U.SW_SHOW) in u.calls
    assert "ShowWindow" not in names(u)           # the synchronous call is the one Windows rewrites


def test_already_foreground_touches_nothing(fake):
    u = fake(foreground=0x508E4)
    assert U.focus_window(0x508E4) is True
    assert u.calls == []
