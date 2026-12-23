"""64 位进程外部内存读取（供 IL2CPP / Unity 后端用）。

纯 ReadProcessMemory，不注入。与 ``pvztools.process`` 的 32 位会话平行：
那套是给原版 C++ 游戏（WOW64）的；这套是给 64 位 Unity(IL2CPP) 进程的。
"""

from __future__ import annotations

import ctypes as _C
import struct
from ctypes import wintypes as _W
from typing import List, Optional, Tuple

__all__ = ["Process64", "ProcessNotFound"]

_k32 = _C.WinDLL("kernel32", use_last_error=True)
_psapi = _C.WinDLL("psapi", use_last_error=True)

_k32.OpenProcess.restype = _W.HANDLE
_k32.OpenProcess.argtypes = [_W.DWORD, _W.BOOL, _W.DWORD]
_k32.ReadProcessMemory.restype = _W.BOOL
_k32.ReadProcessMemory.argtypes = [_W.HANDLE, _C.c_void_p, _C.c_void_p, _C.c_size_t,
                                   _C.POINTER(_C.c_size_t)]
_k32.WriteProcessMemory.restype = _W.BOOL
_k32.WriteProcessMemory.argtypes = [_W.HANDLE, _C.c_void_p, _C.c_void_p, _C.c_size_t,
                                    _C.POINTER(_C.c_size_t)]
_k32.VirtualQueryEx.restype = _C.c_size_t
_k32.VirtualQueryEx.argtypes = [_W.HANDLE, _C.c_void_p, _C.c_void_p, _C.c_size_t]
_k32.CreateToolhelp32Snapshot.restype = _W.HANDLE
_k32.CreateToolhelp32Snapshot.argtypes = [_W.DWORD, _W.DWORD]
_k32.CloseHandle.argtypes = [_W.HANDLE]
_psapi.EnumProcessModulesEx.restype = _W.BOOL
_psapi.EnumProcessModulesEx.argtypes = [_W.HANDLE, _C.c_void_p, _W.DWORD,
                                        _C.POINTER(_W.DWORD), _W.DWORD]
_psapi.GetModuleBaseNameW.restype = _W.DWORD
_psapi.GetModuleBaseNameW.argtypes = [_W.HANDLE, _C.c_void_p, _C.c_wchar_p, _W.DWORD]
_psapi.GetModuleInformation.restype = _W.BOOL
_psapi.GetModuleInformation.argtypes = [_W.HANDLE, _C.c_void_p, _C.c_void_p, _W.DWORD]
_k32.VirtualAllocEx.restype = _C.c_void_p
_k32.VirtualAllocEx.argtypes = [_W.HANDLE, _C.c_void_p, _C.c_size_t, _W.DWORD, _W.DWORD]
_k32.VirtualFreeEx.restype = _W.BOOL
_k32.VirtualFreeEx.argtypes = [_W.HANDLE, _C.c_void_p, _C.c_size_t, _W.DWORD]
_k32.CreateRemoteThread.restype = _W.HANDLE
_k32.CreateRemoteThread.argtypes = [_W.HANDLE, _C.c_void_p, _C.c_size_t, _C.c_void_p,
                                    _C.c_void_p, _W.DWORD, _C.POINTER(_W.DWORD)]
_k32.WaitForSingleObject.restype = _W.DWORD
_k32.WaitForSingleObject.argtypes = [_W.HANDLE, _W.DWORD]
_k32.GetExitCodeThread.restype = _W.BOOL
_k32.GetExitCodeThread.argtypes = [_W.HANDLE, _C.POINTER(_W.DWORD)]

_TH32CS_SNAPPROCESS = 0x2
_PROCESS_QUERY_INFORMATION = 0x0400
_PROCESS_VM_READ = 0x0010
_PROCESS_VM_WRITE = 0x0020
_PROCESS_VM_OPERATION = 0x0008
_MEM_COMMIT = 0x1000
_MEM_PRIVATE = 0x20000
_READABLE = frozenset({0x02, 0x04, 0x20, 0x40})  # RO / RW / EXEC_READ / EXEC_RW
_PAGE_GUARD = 0x100


class ProcessNotFound(RuntimeError):
    pass


class _PROCESSENTRY32(_C.Structure):
    _fields_ = [("dwSize", _W.DWORD), ("cntUsage", _W.DWORD), ("th32ProcessID", _W.DWORD),
                ("th32DefaultHeapID", _C.POINTER(_C.c_ulong)), ("th32ModuleID", _W.DWORD),
                ("cntThreads", _W.DWORD), ("th32ParentProcessID", _W.DWORD),
                ("pcPriClassBase", _C.c_long), ("dwFlags", _W.DWORD),
                ("szExeFile", _C.c_char * 260)]


class _MODULEINFO(_C.Structure):
    _fields_ = [("lpBaseOfDll", _C.c_void_p), ("SizeOfImage", _W.DWORD),
                ("EntryPoint", _C.c_void_p)]


class _MBI(_C.Structure):
    _fields_ = [("BaseAddress", _C.c_void_p), ("AllocationBase", _C.c_void_p),
                ("AllocationProtect", _W.DWORD), ("__a", _W.DWORD),
                ("RegionSize", _C.c_size_t), ("State", _W.DWORD),
                ("Protect", _W.DWORD), ("Type", _W.DWORD)]


def find_pids(exe_name: str) -> List[int]:
    """按 exe 名（如 ``Replanted.exe``）找所有 pid。"""
    snap = _k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    e = _PROCESSENTRY32()
    e.dwSize = _C.sizeof(e)
    out: List[int] = []
    if _k32.Process32First(snap, _C.byref(e)):
        while True:
            if e.szExeFile.decode(errors="ignore").lower() == exe_name.lower():
                out.append(e.th32ProcessID)
            if not _k32.Process32Next(snap, _C.byref(e)):
                break
    _k32.CloseHandle(snap)
    return out


class Process64:
    """一个已打开的 64 位进程的只读句柄。"""

    def __init__(self, pid: int, *, write: bool = False) -> None:
        self.pid = int(pid)
        self.writable = bool(write)
        access = _PROCESS_QUERY_INFORMATION | _PROCESS_VM_READ
        if write:
            access |= _PROCESS_VM_WRITE | _PROCESS_VM_OPERATION
        self.handle = _k32.OpenProcess(access, False, self.pid)
        if not self.handle:
            raise ProcessNotFound(
                "打不开进程 pid=%d（错误 %d，可能需要管理员）"
                % (self.pid, _C.get_last_error())
            )
        self._closed = False

    @classmethod
    def open_by_name(cls, exe_name: str, pid: Optional[int] = None, *,
                     write: bool = False) -> "Process64":
        if pid is not None:
            return cls(pid, write=write)
        pids = find_pids(exe_name)
        if not pids:
            raise ProcessNotFound("没有找到进程 %s" % exe_name)
        return cls(pids[0], write=write)

    # -- 基本读取 --------------------------------------------------------------
    def read(self, addr: int, size: int) -> Optional[bytes]:
        if self._closed or not addr:
            return None
        buf = (_C.c_char * size)()
        got = _C.c_size_t(0)
        if not _k32.ReadProcessMemory(self.handle, _C.c_void_p(addr), buf, size,
                                      _C.byref(got)):
            return None
        return buf.raw[:got.value]

    def u64(self, addr: int) -> Optional[int]:
        d = self.read(addr, 8)
        return struct.unpack("<Q", d)[0] if d and len(d) == 8 else None

    ptr = u64

    def i32(self, addr: int) -> Optional[int]:
        d = self.read(addr, 4)
        return struct.unpack("<i", d)[0] if d and len(d) == 4 else None

    def u32(self, addr: int) -> Optional[int]:
        d = self.read(addr, 4)
        return struct.unpack("<I", d)[0] if d and len(d) == 4 else None

    def f32(self, addr: int) -> Optional[float]:
        d = self.read(addr, 4)
        return struct.unpack("<f", d)[0] if d and len(d) == 4 else None

    def u8(self, addr: int) -> Optional[int]:
        d = self.read(addr, 1)
        return d[0] if d else None

    # -- 写入（需 write=True 打开） -------------------------------------------
    def write(self, addr: int, data: bytes) -> bool:
        if self._closed or not self.writable or not addr:
            return False
        buf = (_C.c_char * len(data)).from_buffer_copy(data)
        wrote = _C.c_size_t(0)
        return bool(_k32.WriteProcessMemory(self.handle, _C.c_void_p(addr), buf,
                                            len(data), _C.byref(wrote)))

    def write_i32(self, addr: int, value: int) -> bool:
        return self.write(addr, struct.pack("<i", int(value)))

    def chain(self, base: int, *offsets: int) -> Optional[int]:
        """指针链：base 先加第 0 个偏移解引用，依次；返回最终地址（未解引用）。

        ``chain(b, a, b, c)`` = ``[[b+a]+b]+c``（最后一个偏移不解引用）。
        """
        addr = base
        for i, off in enumerate(offsets):
            addr = addr + off
            if i < len(offsets) - 1:
                addr = self.u64(addr) or 0
                if not addr:
                    return None
        return addr

    # -- 模块 ------------------------------------------------------------------
    def module_base(self, name: str) -> Tuple[Optional[int], Optional[int]]:
        arr = (_C.c_void_p * 4096)()
        need = _W.DWORD()
        if not _psapi.EnumProcessModulesEx(self.handle, arr, _C.sizeof(arr),
                                           _C.byref(need), 0x03):
            return None, None
        n = min(need.value // _C.sizeof(_C.c_void_p), 4096)
        buf = _C.create_unicode_buffer(260)
        for i in range(n):
            _psapi.GetModuleBaseNameW(self.handle, arr[i], buf, 260)
            if buf.value.lower() == name.lower():
                mi = _MODULEINFO()
                _psapi.GetModuleInformation(self.handle, arr[i], _C.byref(mi),
                                            _C.sizeof(mi))
                return mi.lpBaseOfDll, mi.SizeOfImage
        return None, None

    # -- 扫描 ------------------------------------------------------------------
    def iter_qword(self, needle: int, *, min_region: int = 0,
                   protect=(0x04,), chunk: int = 16 * 1024 * 1024):
        """惰性生成所有 8 字节对齐、值等于 needle 的地址（IL2CPP 对象首字段）。

        惰性的好处：调用方验到第一个真对象就 ``break``，底层扫描随即停止，
        不必扫完整个地址空间。``min_region`` 跳过过小的区域（GC 堆通常很大）；
        ``protect`` 限定页保护（默认只扫 PAGE_READWRITE=0x04，即托管堆，
        跳过代码/只读区，大幅减少读取量）。大区域优先。
        """
        target = struct.pack("<Q", int(needle))
        want = set(protect) if protect else _READABLE
        regions: List[tuple] = []
        addr = 0
        mbi = _MBI()
        while addr < 0x7FFFFFFFFFFF:
            if not _k32.VirtualQueryEx(self.handle, _C.c_void_p(addr), _C.byref(mbi),
                                       _C.sizeof(mbi)):
                break
            base = mbi.BaseAddress or 0
            size = mbi.RegionSize
            nxt = base + size
            if nxt <= addr:
                break
            addr = nxt
            if mbi.State != _MEM_COMMIT or mbi.Type != _MEM_PRIVATE:
                continue
            if (mbi.Protect & 0xFF) not in want or (mbi.Protect & _PAGE_GUARD):
                continue
            if size < min_region:
                continue
            regions.append((size, base))
        regions.sort(reverse=True)
        for size, base in regions:
            off = 0
            while off < size:
                n = min(chunk, size - off)
                data = self.read(base + off, n)
                if not data:
                    break
                i = data.find(target)
                while i >= 0:
                    if (i & 7) == 0:
                        yield base + off + i
                    i = data.find(target, i + 1)
                off += n

    def scan_qword(self, needle: int, *, limit: int = 0, **kw) -> List[int]:
        """收集全部命中（一次性列表）。惰性单个命中用 :meth:`iter_qword`。"""
        out: List[int] = []
        for a in self.iter_qword(needle, **kw):
            out.append(a)
            if limit and len(out) >= limit:
                break
        return out

    def close(self) -> None:
        if not self._closed and self.handle:
            _k32.CloseHandle(self.handle)
        self._closed = True

    @property
    def closed(self) -> bool:
        return self._closed

    def __enter__(self) -> "Process64":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
