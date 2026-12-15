"""主线程调用门：在游戏自己的主线程上调用游戏函数。

**为什么必须是主线程。** ``Board::AddPlant`` 内部会走到
``UnityEngine.Object.Instantiate`` 和 ``Transform.set_parent``——这两个是
Unity 硬性的主线程 API。用 ``CreateRemoteThread`` 从外部线程去调，
``il2cpp_thread_attach`` 只解决了 GC 注册那一半，Unity 那一半照样会炸。

**做法。** 在游戏进程里分配一块可执行内存，写一段 shellcode，然后把
``Board::Update``（Widget 虚方法，每帧被主线程调一次）的头 6 字节换成
一条 ``jmp`` 跳到 shellcode。shellcode 每帧检查一个命令块：没请求就原样
走回去；有请求就**在当前这条线程（即主线程）上**替我们把函数调掉。

这就是 BepInEx 那类 Unity mod 的原理，只是用 shellcode 而不是 C# DLL，
所以 pvztools 仍然是**纯 Python 分发**，不带任何编译产物。

选 ``Board::Update`` 作为 hook 点还有个白拿的好处：它的 ``RCX`` 就是
**当前正在跑的那个 Board**。shellcode 每帧把它抄进命令块，于是找 Board
再也不用扫堆——也就绕开了"上一关的 Board 还留在堆里"那个老坑。

安全边界：

* 打补丁时**挂起进程所有线程**，避免正好写到一半被执行到。
* 只偷 6 字节，且这 6 字节（``push rbx`` / ``sub rsp,0x40``）经反汇编
  确认是位置无关的，可以原样搬进 shellcode 尾部。
* 卸载时先还原字节、等几帧、再释放内存。
* shellcode 在写进游戏之前会被**反汇编自检**一遍（见 tests）。
"""

from __future__ import annotations

import ctypes as _C
import struct
import time
from ctypes import wintypes as _W
from typing import List, Optional

from .memory import Process64

__all__ = ["MainThreadGate", "GateError", "build_stub", "CMD", "STOLEN"]


class GateError(RuntimeError):
    """调用门装 / 卸 / 调用失败。"""


class CMD:
    """命令块布局（相对分配块起始）。"""

    FLAG = 0x00        # u32：1 = 有待执行的请求
    STATUS = 0x04      # u32：0 空闲 / 1 完成 / 2 正在执行
    HEARTBEAT = 0x08   # u64：每帧 +1，用来确认 hook 真的活着
    FN = 0x10          # u64：要调的函数绝对地址
    ARGS = 0x20        # u64 × 8
    RET = 0x60         # u64：返回值
    BOARD = 0x68       # u64：每帧写入的当前 Board*（= Update 的 this）
    SEQ = 0x70         # u64：每完成一次 +1
    SIZE = 0x100       # 命令块占前 0x100，shellcode 从这之后开始


#: shellcode 在分配块里的偏移
STUB_OFF = CMD.SIZE

#: 从 ``Board::Update`` 偷走的字节数（``push rbx`` 2 + ``sub rsp,0x40`` 4）
STOLEN = 6


# --- Win32 补充绑定 -----------------------------------------------------------
_k32 = _C.WinDLL("kernel32", use_last_error=True)
_k32.VirtualProtectEx.restype = _W.BOOL
_k32.VirtualProtectEx.argtypes = [_W.HANDLE, _C.c_void_p, _C.c_size_t, _W.DWORD,
                                  _C.POINTER(_W.DWORD)]
_k32.FlushInstructionCache.restype = _W.BOOL
_k32.FlushInstructionCache.argtypes = [_W.HANDLE, _C.c_void_p, _C.c_size_t]
_k32.VirtualQueryEx.restype = _C.c_size_t
_k32.VirtualQueryEx.argtypes = [_W.HANDLE, _C.c_void_p, _C.c_void_p, _C.c_size_t]
_k32.VirtualAllocEx.restype = _C.c_void_p
_k32.VirtualAllocEx.argtypes = [_W.HANDLE, _C.c_void_p, _C.c_size_t, _W.DWORD, _W.DWORD]
_k32.VirtualFreeEx.restype = _W.BOOL
_k32.VirtualFreeEx.argtypes = [_W.HANDLE, _C.c_void_p, _C.c_size_t, _W.DWORD]
_k32.OpenThread.restype = _W.HANDLE
_k32.OpenThread.argtypes = [_W.DWORD, _W.BOOL, _W.DWORD]
_k32.SuspendThread.restype = _W.DWORD
_k32.SuspendThread.argtypes = [_W.HANDLE]
_k32.ResumeThread.restype = _W.DWORD
_k32.ResumeThread.argtypes = [_W.HANDLE]
_k32.CreateToolhelp32Snapshot.restype = _W.HANDLE
_k32.CreateToolhelp32Snapshot.argtypes = [_W.DWORD, _W.DWORD]
_k32.Thread32First.restype = _W.BOOL
_k32.Thread32Next.restype = _W.BOOL
_k32.CloseHandle.argtypes = [_W.HANDLE]
_k32.GetExitCodeProcess.restype = _W.BOOL
_k32.GetExitCodeProcess.argtypes = [_W.HANDLE, _C.POINTER(_W.DWORD)]

_MEM_COMMIT = 0x1000
_MEM_RESERVE = 0x2000
_MEM_RELEASE = 0x8000
_MEM_FREE = 0x10000
_PAGE_EXECUTE_READWRITE = 0x40
_TH32CS_SNAPTHREAD = 0x4
_THREAD_SUSPEND_RESUME = 0x0002
_GRANULARITY = 0x10000
_STILL_ACTIVE = 259


class _MBI(_C.Structure):
    _fields_ = [("BaseAddress", _C.c_void_p), ("AllocationBase", _C.c_void_p),
                ("AllocationProtect", _W.DWORD), ("__align", _W.DWORD),
                ("RegionSize", _C.c_size_t), ("State", _W.DWORD),
                ("Protect", _W.DWORD), ("Type", _W.DWORD), ("__align2", _W.DWORD)]


class _THREADENTRY32(_C.Structure):
    _fields_ = [("dwSize", _W.DWORD), ("cntUsage", _W.DWORD),
                ("th32ThreadID", _W.DWORD), ("th32OwnerProcessID", _W.DWORD),
                ("tpBasePri", _C.c_long), ("tpDeltaPri", _C.c_long),
                ("dwFlags", _W.DWORD)]


# --- shellcode ----------------------------------------------------------------
def build_stub(cmd_addr: int, stub_addr: int, stolen: bytes,
               resume_addr: int) -> bytes:
    """手工汇编 shellcode。

    纯函数，不碰进程——所以可以在写进游戏之前先离线反汇编自检一遍。

    ``cmd_addr`` 命令块地址；``stub_addr`` shellcode 将被放到的地址（末尾
    那条 ``jmp`` 的 rel32 要用）；``stolen`` 从原函数搬来的字节；
    ``resume_addr`` 执行完原始字节后跳回去的地址。
    """
    def imm64(v: int) -> bytes:
        return struct.pack("<Q", v & 0xFFFFFFFFFFFFFFFF)

    body = bytearray()
    # 保存易失寄存器。7 个 push 之后 RSP 正好 16 字节对齐（函数入口 RSP≡8，
    # 8-56 ≡ 0 mod 16），后面 sub 0x40 仍对齐，call 时符合 Win64 ABI。
    body += bytes([0x50, 0x51, 0x52,             # push rax / rcx / rdx
                   0x41, 0x50, 0x41, 0x51,       # push r8 / r9
                   0x41, 0x52, 0x41, 0x53])      # push r10 / r11
    body += b"\x49\xBB" + imm64(cmd_addr)        # mov r11, CMD
    body += b"\x49\xFF\x43" + bytes([CMD.HEARTBEAT])   # inc qword [r11+HEARTBEAT]
    body += b"\x49\x89\x4B" + bytes([CMD.BOARD])       # mov [r11+BOARD], rcx
    body += b"\x41\x83\x3B\x01"                  # cmp dword [r11+FLAG], 1

    call = bytearray()
    call += b"\x41\xC7\x43" + bytes([CMD.STATUS]) + b"\x02\x00\x00\x00"  # STATUS=2
    call += b"\x48\x83\xEC\x40"                  # sub rsp, 0x40（影子区 + 4 个栈参）
    for i, disp in enumerate((0x20, 0x28, 0x30, 0x38)):
        src = CMD.ARGS + (4 + i) * 8
        call += b"\x49\x8B\x43" + bytes([src])            # mov rax, [r11+args[4+i]]
        call += b"\x48\x89\x44\x24" + bytes([disp])       # mov [rsp+disp], rax
    call += b"\x49\x8B\x4B" + bytes([CMD.ARGS + 0])       # mov rcx, [r11+args0]
    call += b"\x49\x8B\x53" + bytes([CMD.ARGS + 8])       # mov rdx, [r11+args1]
    call += b"\x4D\x8B\x43" + bytes([CMD.ARGS + 16])      # mov r8,  [r11+args2]
    call += b"\x4D\x8B\x4B" + bytes([CMD.ARGS + 24])      # mov r9,  [r11+args3]
    call += b"\x49\x8B\x43" + bytes([CMD.FN])             # mov rax, [r11+FN]
    call += b"\xFF\xD0"                                   # call rax
    call += b"\x48\x83\xC4\x40"                           # add rsp, 0x40
    call += b"\x49\xBB" + imm64(cmd_addr)        # mov r11, CMD（被调函数会破坏 r11）
    call += b"\x49\x89\x43" + bytes([CMD.RET])            # mov [r11+RET], rax
    call += b"\x49\xFF\x43" + bytes([CMD.SEQ])            # inc qword [r11+SEQ]
    call += b"\x41\xC7\x03\x00\x00\x00\x00"               # mov dword [r11+FLAG], 0
    call += b"\x41\xC7\x43" + bytes([CMD.STATUS]) + b"\x01\x00\x00\x00"  # STATUS=1

    if len(call) > 127:      # jne 走 rel8；超了说明我算错了，宁可现在炸
        raise GateError("shellcode 调用段过长，rel8 跳不过去")
    body += b"\x75" + bytes([len(call)])         # jne .done
    body += call
    # .done：按相反顺序弹回
    body += bytes([0x41, 0x5B, 0x41, 0x5A,       # pop r11 / r10
                   0x41, 0x59, 0x41, 0x58,       # pop r9 / r8
                   0x5A, 0x59, 0x58])            # pop rdx / rcx / rax
    body += stolen                               # 原函数被偷走的字节，原样执行
    here = stub_addr + len(body) + 5             # jmp 回原函数 stolen 之后
    body += b"\xE9" + struct.pack("<i", resume_addr - here)
    return bytes(body)


# --- 调用门 -------------------------------------------------------------------
class MainThreadGate:
    """把函数调用送进游戏主线程执行。"""

    def __init__(self, proc: Process64, module_base: int, hook_rva: int) -> None:
        self.proc = proc
        self.module_base = module_base
        self.hook_addr = module_base + hook_rva
        self.block: Optional[int] = None
        self._orig: Optional[bytes] = None
        self._suspended: List[int] = []

    # -- 安装 / 卸载 -----------------------------------------------------------
    def install(self) -> None:
        if self.block is not None:
            return
        if not self.proc.writable:
            raise GateError("调用门需要以 write=True 附加进程")
        orig = self.proc.read(self.hook_addr, STOLEN)
        if not orig or len(orig) != STOLEN:
            raise GateError("读不到 hook 点的原始字节")
        if orig[0] == 0xE9:
            raise GateError("hook 点已被占用（上次没卸载干净？重启游戏即可）")

        block = self._alloc_near(self.hook_addr, 0x1000)
        if not block:
            raise GateError("在模块 ±2GB 内分配不到可执行内存")
        stub_addr = block + STUB_OFF
        try:
            stub = build_stub(block, stub_addr, orig, self.hook_addr + STOLEN)
            if len(stub) > 0x1000 - STUB_OFF:
                raise GateError("shellcode 超出分配块")
            rel = stub_addr - (self.hook_addr + 5)
            if not (-2 ** 31 <= rel < 2 ** 31):
                raise GateError("shellcode 离 hook 点太远，rel32 跳不到")
            # 命令块清零 + 写 shellcode，**最后**才改原函数——顺序不能反，
            # 否则主线程会跳进一段还没写好的内存。
            if not self.proc.write(block, b"\x00" * CMD.SIZE):
                raise GateError("清空命令块失败")
            if not self.proc.write(stub_addr, stub):
                raise GateError("写 shellcode 失败")
            patch = b"\xE9" + struct.pack("<i", rel) + b"\x90" * (STOLEN - 5)
            self._suspend_others()
            try:
                self._write_code(self.hook_addr, patch)
            finally:
                self._resume_others()
        except Exception:
            self._free(block)
            raise
        self.block, self._orig = block, orig

    def process_alive(self) -> bool:
        """目标进程还在不在。"""
        code = _W.DWORD()
        if not _k32.GetExitCodeProcess(self.proc.handle, _C.byref(code)):
            return False
        return code.value == _STILL_ACTIVE

    def uninstall(self) -> None:
        """还原字节再释放内存。中间等几帧，免得有线程正好还在 shellcode 里。

        游戏已经退出时安静收场——死进程里没有补丁可还原，也没有内存要放。
        但**活进程**上还原失败必须抛出来：那才是真把补丁留在了游戏里。
        """
        if self.block is None:
            return
        if not self.process_alive():
            self.block, self._orig = None, None
            return
        if self._orig:
            self._suspend_others()
            try:
                self._write_code(self.hook_addr, self._orig)
            finally:
                self._resume_others()
        time.sleep(0.15)
        self._free(self.block)
        self.block, self._orig = None, None

    def __enter__(self) -> "MainThreadGate":
        self.install()
        return self

    def __exit__(self, *exc) -> None:
        self.uninstall()

    @property
    def installed(self) -> bool:
        return self.block is not None

    # -- 状态 ------------------------------------------------------------------
    def _q(self, off: int) -> int:
        if self.block is None:
            return 0
        return self.proc.u64(self.block + off) or 0

    @property
    def heartbeat(self) -> int:
        """每帧 +1。不动 = 主线程没在跑我们的代码（不在关卡 / 暂停 / 没装上）。"""
        return self._q(CMD.HEARTBEAT)

    @property
    def board(self) -> int:
        """当前正在 Update 的 Board*——游戏自己给的，不用扫堆。"""
        return self._q(CMD.BOARD)

    def alive(self, wait: float = 0.35) -> bool:
        a = self.heartbeat
        time.sleep(wait)
        return self.heartbeat != a

    # -- 调用 ------------------------------------------------------------------
    def call(self, fn: int, *args: int, timeout: float = 3.0) -> Optional[int]:
        """在主线程上调 ``fn(*args)`` 并返回其返回值（最多 8 个整型参数）。

        超时返回 ``None``——通常意味着游戏不在关卡里（``Board::Update``
        压根没被调用）或者已暂停。
        """
        if self.block is None:
            raise GateError("调用门未安装")
        if len(args) > 8:
            raise GateError("最多 8 个参数")
        buf = bytearray(struct.pack("<Q", fn))
        buf += b"\x00" * (CMD.ARGS - CMD.FN - 8)     # FN 与 ARGS 之间的空档
        for i in range(8):
            v = int(args[i]) if i < len(args) else 0
            buf += struct.pack("<q" if v < 0 else "<Q", v)
        seq0 = self._q(CMD.SEQ)
        # 先写参数、**最后**才立 FLAG：x86 的存储之间不会重排，所以
        # shellcode 看到 FLAG=1 时参数一定已经就位。
        if not self.proc.write(self.block + CMD.FN, bytes(buf)):
            raise GateError("写命令块失败")
        if not self.proc.write(self.block + CMD.FLAG, struct.pack("<I", 1)):
            raise GateError("写命令块失败")
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._q(CMD.SEQ) != seq0:
                return self._q(CMD.RET)
            time.sleep(0.002)
        # 超时就撤回请求，免得玩家回到关卡时突然执行一条陈旧命令
        self.proc.write(self.block + CMD.FLAG, struct.pack("<I", 0))
        return None

    # -- 底层 ------------------------------------------------------------------
    def _write_code(self, addr: int, data: bytes) -> None:
        old = _W.DWORD()
        h = self.proc.handle
        if not _k32.VirtualProtectEx(h, _C.c_void_p(addr), len(data),
                                     _PAGE_EXECUTE_READWRITE, _C.byref(old)):
            raise GateError("VirtualProtectEx 失败（权限不够？）")
        try:
            if not self.proc.write(addr, data):
                raise GateError("改写代码失败")
        finally:
            tmp = _W.DWORD()
            _k32.VirtualProtectEx(h, _C.c_void_p(addr), len(data), old.value,
                                  _C.byref(tmp))
        _k32.FlushInstructionCache(h, _C.c_void_p(addr), len(data))

    def _alloc_near(self, target: int, size: int) -> Optional[int]:
        """在 ``target`` ±2GB 内分配可执行内存，好让 5 字节 rel32 够得着。"""
        h = self.proc.handle
        mbi = _MBI()
        lo = max(0x10000, target - 0x70000000)
        hi = target + 0x70000000
        addr = lo
        while addr < hi:
            if not _k32.VirtualQueryEx(h, _C.c_void_p(addr), _C.byref(mbi),
                                       _C.sizeof(mbi)):
                break
            base = int(mbi.BaseAddress or addr)
            region = int(mbi.RegionSize or _GRANULARITY)
            if mbi.State == _MEM_FREE and region >= size:
                cand = (base + _GRANULARITY - 1) & ~(_GRANULARITY - 1)
                while cand + size <= base + region and cand < hi:
                    got = _k32.VirtualAllocEx(h, _C.c_void_p(cand), size,
                                              _MEM_COMMIT | _MEM_RESERVE,
                                              _PAGE_EXECUTE_READWRITE)
                    if got:
                        return int(got)
                    cand += _GRANULARITY
            addr = base + region
        return None

    def _free(self, block: int) -> None:
        _k32.VirtualFreeEx(self.proc.handle, _C.c_void_p(block), 0, _MEM_RELEASE)

    def _thread_ids(self) -> List[int]:
        snap = _k32.CreateToolhelp32Snapshot(_TH32CS_SNAPTHREAD, 0)
        if not snap or snap == _C.c_void_p(-1).value:
            return []
        out: List[int] = []
        te = _THREADENTRY32()
        te.dwSize = _C.sizeof(te)
        try:
            ok = _k32.Thread32First(snap, _C.byref(te))
            while ok:
                if te.th32OwnerProcessID == self.proc.pid:
                    out.append(te.th32ThreadID)
                ok = _k32.Thread32Next(snap, _C.byref(te))
        finally:
            _k32.CloseHandle(snap)
        return out

    def _suspend_others(self) -> None:
        """打补丁期间挂起游戏所有线程——6 字节不是原子写，不能让谁执行到一半。"""
        self._suspended = []
        for tid in self._thread_ids():
            h = _k32.OpenThread(_THREAD_SUSPEND_RESUME, False, tid)
            if not h:
                continue
            if _k32.SuspendThread(h) != 0xFFFFFFFF:
                self._suspended.append(h)
            else:
                _k32.CloseHandle(h)

    def _resume_others(self) -> None:
        for h in self._suspended:
            _k32.ResumeThread(h)
            _k32.CloseHandle(h)
        self._suspended = []
