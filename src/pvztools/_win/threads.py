"""Where is a thread of a 32-bit (WOW64) process executing right now?

Used by the remote-call executor to prove that the game's main thread is
parked on the ``main_loop_block`` jump instead of guessing it from a counter
that merely stopped moving.
"""
from __future__ import annotations

import ctypes
import struct
from typing import Optional

from . import kernel32 as _k

__all__ = ["main_thread_id", "ThreadEip"]

_TH32CS_SNAPTHREAD = 0x4
_ACCESS = 0x0002 | 0x0008 | 0x0040      # SUSPEND_RESUME | GET_CONTEXT | QUERY_INFORMATION
_WOW64_CONTEXT_CONTROL = 0x00010001
_CONTEXT_SIZE = 716                      # sizeof(WOW64_CONTEXT)
_EIP_OFFSET = 184
_FAILED = 0xFFFFFFFF


class _THREADENTRY32(ctypes.Structure):
    _fields_ = [("dwSize", ctypes.c_uint32), ("cntUsage", ctypes.c_uint32),
                ("th32ThreadID", ctypes.c_uint32), ("th32OwnerProcessID", ctypes.c_uint32),
                ("tpBasePri", ctypes.c_long), ("tpDeltaPri", ctypes.c_long), ("dwFlags", ctypes.c_uint32)]


_api = None


def _dll():
    global _api
    if _api is None:
        _k._kernel32()                   # raises WinApiError off Windows
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        H, D, P = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p
        for name, res, args in (
                ("CreateToolhelp32Snapshot", H, [D, D]), ("Thread32First", ctypes.c_int, [H, P]),
                ("Thread32Next", ctypes.c_int, [H, P]), ("OpenThread", H, [D, ctypes.c_int, D]),
                ("GetThreadTimes", ctypes.c_int, [H, P, P, P, P]), ("CloseHandle", ctypes.c_int, [H]),
                ("SuspendThread", D, [H]), ("ResumeThread", D, [H]),
                ("Wow64GetThreadContext", ctypes.c_int, [H, P])):
            f = getattr(k, name)
            f.restype, f.argtypes = res, args
        _api = k
    return _api


def main_thread_id(pid: int) -> Optional[int]:
    """The oldest thread of ``pid`` (= the one that runs WinMain)."""
    k = _dll()
    snap = k.CreateToolhelp32Snapshot(_TH32CS_SNAPTHREAD, 0)
    if not snap or snap == _k.INVALID_HANDLE_VALUE:
        return None
    best = None
    try:
        te = _THREADENTRY32()
        te.dwSize = ctypes.sizeof(te)
        ok = k.Thread32First(snap, ctypes.byref(te))
        while ok:
            if te.th32OwnerProcessID == pid:
                h = k.OpenThread(_ACCESS, 0, te.th32ThreadID)
                if h:
                    t = [ctypes.c_uint64() for _ in range(4)]
                    if k.GetThreadTimes(h, *[ctypes.byref(q) for q in t]):
                        best = min(best or (t[0].value, te.th32ThreadID), (t[0].value, te.th32ThreadID))
                    k.CloseHandle(h)
            ok = k.Thread32Next(snap, ctypes.byref(te))
    finally:
        k.CloseHandle(snap)
    return best[1] if best else None


class ThreadEip:
    """Sample the EIP of one thread (suspended only for the read itself)."""

    def __init__(self, tid: int) -> None:
        self.tid = tid
        self._h = _dll().OpenThread(_ACCESS, 0, tid)
        if not self._h:
            _k._raise("OpenThread", "tid=%d" % tid)

    def read(self) -> Optional[int]:
        k = _dll()
        buf = (ctypes.c_uint32 * (_CONTEXT_SIZE // 4))()
        buf[0] = _WOW64_CONTEXT_CONTROL
        if k.SuspendThread(self._h) == _FAILED:
            return None
        try:
            ok = k.Wow64GetThreadContext(self._h, ctypes.byref(buf))
        finally:
            k.ResumeThread(self._h)
        return struct.unpack_from("<I", buf, _EIP_OFFSET)[0] if ok else None

    def close(self) -> None:
        if self._h:
            _dll().CloseHandle(self._h)
            self._h = None

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:  # noqa: BLE001 -- interpreter shutdown
            pass
