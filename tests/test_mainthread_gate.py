"""主线程调用门的 shellcode 自检（纯离线，不碰游戏、不写任何进程）。

这段 shellcode 一旦有错，代价是游戏当场崩溃——所以它必须能在**不运行**的
前提下被验证。这里用 capstone 把生成的字节反汇编回来，逐条核对语义、
栈对齐和跳转目标。
"""

from __future__ import annotations

import struct

import pytest

from pvztools.il2cpp.mainthread import CMD, STOLEN, STUB_OFF, build_stub

capstone = pytest.importorskip("capstone")


#: ``Board::Update`` 真实的头 6 字节（``push rbx`` + ``sub rsp,0x40``）
STOLEN_BYTES = bytes([0x40, 0x53, 0x48, 0x83, 0xEC, 0x40])
BLOCK = 0x17FE00000
STUB = BLOCK + STUB_OFF
HOOK = 0x180676420


def _stub(block=BLOCK, stub=STUB, stolen=STOLEN_BYTES, resume=HOOK + STOLEN):
    return build_stub(block, stub, stolen, resume)


def _d(v: int) -> str:
    """按 capstone 的习惯格式化立即数：<10 用十进制，其余用十六进制。"""
    return str(v) if v < 10 else hex(v)


def _disasm(code, addr=STUB):
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    return list(md.disasm(code, addr))


def test_stub_disassembles_completely():
    """每个字节都必须落在合法指令里——有残字节说明我手工编码错了。"""
    code = _stub()
    ins = _disasm(code)
    assert sum(i.size for i in ins) == len(code)


def test_call_site_is_16byte_aligned():
    """Win64 ABI：``call`` 那一刻 RSP 必须 16 字节对齐，否则被调函数里
    任何一条 movaps 都会当场炸。"""
    rsp = 8            # 函数入口：caller 的 call 压了返回地址
    seen_call = False
    for i in _disasm(_stub()):
        if i.mnemonic == "push":
            rsp -= 8
        elif i.mnemonic == "pop":
            rsp += 8
        elif i.mnemonic in ("sub", "add") and i.op_str.startswith("rsp"):
            delta = int(i.op_str.split(",")[1], 16)
            rsp += -delta if i.mnemonic == "sub" else delta
        elif i.mnemonic == "call":
            assert rsp % 16 == 0, "call 时 RSP 未 16 对齐"
            seen_call = True
    assert seen_call


def test_stack_is_balanced_and_matches_original_prologue():
    """跑完之后的 RSP 位移必须与原始 prologue 一模一样（-8 -0x40），
    否则原函数后半段会读错自己的局部变量。"""
    rsp = 0
    for i in _disasm(_stub()):
        if i.mnemonic == "push":
            rsp -= 8
        elif i.mnemonic == "pop":
            rsp += 8
        elif i.mnemonic in ("sub", "add") and i.op_str.startswith("rsp"):
            delta = int(i.op_str.split(",")[1], 16)
            rsp += -delta if i.mnemonic == "sub" else delta
    assert rsp == -0x48        # push rbx (-8) + sub rsp,0x40


def test_all_volatile_registers_are_saved_and_restored():
    """Win64 的易失寄存器里，我们会动的必须存回来——尤其 RCX/RDX 是
    ``Update`` 的 this 和 MethodInfo*，弄丢就完了。"""
    ins = _disasm(_stub())
    pushed = [i.op_str for i in ins if i.mnemonic == "push" and i.op_str != "rbx"]
    popped = [i.op_str for i in ins if i.mnemonic == "pop"]
    assert pushed == ["rax", "rcx", "rdx", "r8", "r9", "r10", "r11"]
    assert popped == list(reversed(pushed))


def test_stolen_bytes_are_replayed_verbatim():
    """搬走的原始字节必须原样出现在 shellcode 末尾（jmp 之前）。"""
    code = _stub()
    assert code[-5 - STOLEN:-5] == STOLEN_BYTES


def test_tail_jump_returns_past_the_patch():
    """末尾必须跳回 hook 点 + 已搬走的字节数，不能跳回函数开头（那是死循环）。"""
    code = _stub()
    assert code[-5] == 0xE9
    rel = struct.unpack("<i", code[-4:])[0]
    assert STUB + len(code) + rel == HOOK + STOLEN


def test_branch_skips_exactly_the_call_section():
    """没有请求时的 ``jne`` 必须正好落在弹寄存器那条指令上——落偏一个字节
    就会把参数当指令执行。"""
    ins = _disasm(_stub())
    jne = next(i for i in ins if i.mnemonic == "jne")
    target = int(jne.op_str, 16)
    landing = next(i for i in ins if i.address == target)
    assert landing.mnemonic == "pop" and landing.op_str == "r11"


def test_heartbeat_and_board_are_written_every_frame():
    """心跳和 Board* 的记录必须在分支**之前**——不管有没有请求都要更新，
    否则没法用心跳判断 hook 是否活着。"""
    ins = _disasm(_stub())
    jne_at = next(i.address for i in ins if i.mnemonic == "jne")
    before = [i for i in ins if i.address < jne_at]
    assert any(i.mnemonic == "inc" and _d(CMD.HEARTBEAT) in i.op_str for i in before)
    assert any(i.mnemonic == "mov" and i.op_str.endswith(", rcx") and
               _d(CMD.BOARD) in i.op_str for i in before)


def test_arguments_go_to_the_win64_slots():
    """前 4 个参数进 RCX/RDX/R8/R9，后 4 个进 [rsp+0x20..0x38]。"""
    text = "\n".join("%s %s" % (i.mnemonic, i.op_str) for i in _disasm(_stub()))
    for reg, off in (("rcx", 0x20), ("rdx", 0x28), ("r8", 0x30), ("r9", 0x38)):
        assert "mov %s, qword ptr [r11 + %s]" % (reg, _d(off)) in text
    for disp in (0x20, 0x28, 0x30, 0x38):
        assert "mov qword ptr [rsp + %s], rax" % _d(disp) in text


def test_r11_is_reloaded_after_the_call():
    """被调函数会破坏 R11（易失），所以回来后写返回值之前必须重新加载。"""
    ins = _disasm(_stub())
    call_at = next(i.address for i in ins if i.mnemonic == "call")
    after = [i for i in ins if i.address > call_at]
    reload_at = next(i.address for i in after if i.mnemonic == "movabs"
                     and i.op_str.startswith("r11"))
    ret_write = next(i.address for i in after if i.mnemonic == "mov"
                     and _d(CMD.RET) in i.op_str)
    assert reload_at < ret_write


def test_flag_cleared_before_status_done():
    """先清 FLAG 再置 STATUS=done：反过来的话轮询方看到 done 时请求还立着，
    下一帧会被重复执行一次。"""
    ins = _disasm(_stub())
    call_at = next(i.address for i in ins if i.mnemonic == "call")
    after = [i for i in ins if i.address > call_at and i.mnemonic == "mov"]
    clear = next(i.address for i in after if i.op_str == "dword ptr [r11], 0")
    done = next(i.address for i in after
                if i.op_str == "dword ptr [r11 + %s], 1" % _d(CMD.STATUS))
    assert clear < done


def test_seq_increments_so_caller_can_detect_completion():
    """轮询方靠 SEQ 变化判断完成——比看 STATUS 稳（不会 ABA）。"""
    ins = _disasm(_stub())
    assert any(i.mnemonic == "inc" and _d(CMD.SEQ) in i.op_str for i in ins)


def test_stub_fits_in_the_allocated_block():
    assert len(_stub()) <= 0x1000 - STUB_OFF


def test_cmd_layout_does_not_overlap():
    """命令块字段不能互相压：ARGS 是 8 个 qword，后面才是 RET。"""
    assert CMD.ARGS + 8 * 8 == CMD.RET
    assert CMD.RET + 8 == CMD.BOARD
    assert CMD.BOARD + 8 == CMD.SEQ
    assert CMD.SEQ + 8 <= CMD.SIZE


def test_all_cmd_offsets_are_disp8_encodable():
    """shellcode 用的是 disp8 寻址，命令块字段偏移必须 < 0x80。"""
    for name in ("FLAG", "STATUS", "HEARTBEAT", "FN", "RET", "BOARD", "SEQ"):
        assert getattr(CMD, name) < 0x80
    assert CMD.ARGS + 7 * 8 < 0x80


def test_branch_stays_within_rel8_range():
    """跳过调用段用的是 rel8（最远 127 字节）。真超了 build_stub 会抛
    GateError；这里守住它没有悄悄逼近上限。"""
    ins = _disasm(_stub())
    jne = next(i for i in ins if i.mnemonic == "jne")
    assert int(jne.op_str, 16) - (jne.address + jne.size) <= 127


def test_build_stub_is_pure():
    """同样输入必须给出同样字节——它是要被写进别人进程的东西。"""
    assert _stub() == _stub()


def test_different_block_address_changes_only_the_immediates():
    a = _stub(block=BLOCK, stub=STUB)
    b = _stub(block=BLOCK + 0x10000, stub=STUB + 0x10000)
    assert len(a) == len(b) and a != b


# --- 卸载的健壮性 -------------------------------------------------------------

class _DeadProc:
    """一个已经退出的进程：句柄还在，但什么都写不进去。"""
    pid = 1
    handle = 1
    writable = True
    writes = 0

    def write(self, addr, data):
        _DeadProc.writes += 1
        return False


def test_uninstall_is_quiet_when_the_game_has_exited():
    """游戏关掉时不该抛异常吓人——死进程里没有补丁可还原。"""
    from pvztools.il2cpp.mainthread import MainThreadGate

    gate = MainThreadGate(_DeadProc(), 0x180000000, 0x676420)
    gate.block, gate._orig = 0x1000, STOLEN_BYTES
    gate.process_alive = lambda: False
    _DeadProc.writes = 0
    gate.uninstall()
    assert gate.block is None and gate._orig is None
    assert _DeadProc.writes == 0      # 一个字节都不该往死进程里写


def test_uninstall_still_raises_when_the_process_is_alive():
    """活进程上还原失败必须抛出来：那才是真把补丁留在了游戏里。"""
    from pvztools.il2cpp.mainthread import GateError, MainThreadGate

    gate = MainThreadGate(_DeadProc(), 0x180000000, 0x676420)
    gate.block, gate._orig = 0x1000, STOLEN_BYTES
    gate.process_alive = lambda: True
    gate._suspend_others = lambda: None
    gate._resume_others = lambda: None
    with pytest.raises(GateError):
        gate.uninstall()


def test_uninstall_on_a_never_installed_gate_is_a_noop():
    from pvztools.il2cpp.mainthread import MainThreadGate

    gate = MainThreadGate(_DeadProc(), 0x180000000, 0x676420)
    gate.uninstall()          # 不该抛
    assert gate.block is None
