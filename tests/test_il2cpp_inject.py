"""注入层的参数编排测试（假调用门，不碰游戏、不写任何进程）。

重点是**参数摆放**：AddPlant 的 X 是列、Y 是行，一旦调反了在实机上就是
种到别的格子，而且不会报错。这类错误必须在离线测试里拦住。
"""

from __future__ import annotations

import pytest

from pvztools.il2cpp.inject import Injector
from pvztools.il2cpp.mainthread import GateError
from pvztools.il2cpp.profile import REPLANTED

BASE = 0x180000000
BOARD = 0xABCD000


class _FakeProc:
    pid = 1234
    writable = True

    def __init__(self, mem=None):
        self.mem = mem or {}

    def u8(self, addr):
        return self.mem.get(addr, 0)

    def i32(self, addr):
        return self.mem.get(addr, 0)

    def u64(self, addr):
        return self.mem.get(addr, 0)


class _FakeReader:
    def __init__(self, proc=None, plants=()):
        self.proc = proc or _FakeProc()
        self.profile = REPLANTED
        self.base = BASE
        self._plants = list(plants)

    def board(self):
        return BOARD

    def plants(self):
        return list(self._plants)

    def _pool(self, field, cls):
        return 1

    def _live_items(self, pool, cls):
        return iter(getattr(self, "_addrs", ()))


class _FakeGate:
    """记录每次调用的参数，返回一个可控的返回值。"""

    def __init__(self, ret=0x1234):
        self.calls = []
        self.ret = ret
        self.block = 1
        self.board = 0

    def call(self, fn, *args, timeout=3.0):
        self.calls.append((fn, args))
        return self.ret() if callable(self.ret) else self.ret


def _inj(reader=None, ret=0x1234):
    inj = Injector(reader or _FakeReader())
    inj.gate = _FakeGate(ret)
    return inj


# --- AddPlant 参数编排 --------------------------------------------------------

def test_add_plant_passes_col_as_x_and_row_as_y():
    """游戏的 theGridX 是**列**、theGridY 是**行**——调反了会种错格子。"""
    inj = _inj()
    inj.add_plant(row=2, col=7, seed_type=47)
    fn, args = inj.gate.calls[0]
    assert fn == BASE + REPLANTED.functions["Board::AddPlant"]
    assert args[0] == BOARD
    assert args[1] == 7      # theGridX = 列
    assert args[2] == 2      # theGridY = 行
    assert args[3] == 47


def test_add_plant_tail_args_match_the_games_own_call_site():
    """反汇编 23 处调用点，游戏自己传的都是 imitater=-1、两个 bool=0、
    MethodInfo*=0。我们必须逐字节一致。"""
    inj = _inj()
    inj.add_plant(0, 0, 1)
    _, args = inj.gate.calls[0]
    assert args[4] == -1     # imitaterType = SeedType.NONE
    assert args[5] == 0      # forceDecemberContent
    assert args[6] == 0      # forceNormalContent
    assert args[7] == 0      # MethodInfo*
    assert len(args) == 8


def test_add_plant_honours_explicit_imitater():
    inj = _inj()
    inj.add_plant(1, 1, 30, imitater=3)
    assert inj.gate.calls[0][1][4] == 3


def test_add_plant_returns_none_when_game_returns_null():
    """AddPlant 返回 NULL 表示没种上，不能当成功。"""
    inj = _inj(ret=0)
    assert inj.add_plant(0, 0, 1) is None


def test_add_plant_returns_the_plant_pointer():
    inj = _inj(ret=0xDEADBEEF)
    assert inj.add_plant(0, 0, 1) == 0xDEADBEEF


def test_add_plant_without_board_does_not_call():
    """拿不到 Board 时必须直接放弃，绝不能拿 0 当 this 调进去。"""
    reader = _FakeReader()
    reader.board = lambda: None
    inj = _inj(reader)
    assert inj.add_plant(0, 0, 1) is None
    assert inj.gate.calls == []


# --- Board 来源优先级 ---------------------------------------------------------

def test_board_prefers_the_gate_capture_over_heap_scan():
    """调用门每帧抄的是 Update 的 this，比扫堆权威（堆里有旧关卡的 Board）。"""
    inj = _inj()
    inj.gate.board = 0x999
    assert inj.board() == 0x999


def test_board_falls_back_to_reader_when_gate_has_none():
    inj = _inj()
    inj.gate.board = 0
    assert inj.board() == BOARD


# --- 玉米加农炮 ---------------------------------------------------------------

def test_fire_cob_converts_grid_to_board_pixels():
    """CobCannonFire 要的是棋盘像素坐标，不是格号。草地 (2,7) = (600,280)。"""
    from pvztools.il2cpp.board_input import grid_to_board

    inj = _inj()
    inj._background = lambda: 0
    inj.fire_cob(0x111, row=2, col=7)
    fn, args = inj.gate.calls[0]
    assert fn == BASE + REPLANTED.functions["Plant::CobCannonFire"]
    assert args[0] == 0x111
    assert (args[1], args[2]) == tuple(int(v) for v in grid_to_board(2, 7, 0))
    assert args[3] == 0                     # MethodInfo*


def test_fire_cob_uses_the_current_background_for_y():
    """屋顶和草地的行高不一样，用错背景会打偏一整行。"""
    inj = _inj()
    inj._background = lambda: 0
    inj.fire_cob(1, 0, 0)
    lawn_y = inj.gate.calls[0][1][2]
    inj.gate.calls.clear()
    inj._background = lambda: 4          # 屋顶
    inj.fire_cob(1, 0, 0)
    roof_y = inj.gate.calls[0][1][2]
    assert lawn_y != roof_y


def test_cob_state_constants():
    """实机确认的炮状态机：35 刚种下 -> (约 5 秒) -> 37 装填好 -> 38 发射。"""
    assert Injector.COB_UNARMED == 35
    assert Injector.COB_READY == 37
    assert Injector.COB == 47


def test_fire_all_cobs_pairs_ready_cobs_with_targets():
    inj = _inj()
    inj._background = lambda: 0
    inj.cobs = lambda ready_only=False: [{"addr": 1, "row": 0, "col": 0, "ready": True},
                                         {"addr": 2, "row": 1, "col": 0, "ready": True}]
    assert inj.fire_all_cobs([(0, 8), (1, 8)], gap=0) == 2
    assert [c[1][0] for c in inj.gate.calls] == [1, 2]


def test_fire_all_cobs_stops_at_the_shorter_of_cobs_and_targets():
    """炮比目标多时不能瞎打——多出来的炮留着。"""
    inj = _inj()
    inj._background = lambda: 0
    inj.cobs = lambda ready_only=False: [{"addr": i, "row": 0, "col": 0, "ready": True}
                                         for i in (1, 2, 3)]
    assert inj.fire_all_cobs([(0, 8)], gap=0) == 1


# --- 布阵顺序 -----------------------------------------------------------------

class _Cell:
    def __init__(self, row, col, plant=None, container=None, shell=None):
        self.row, self.col = row, col
        self.plant, self.container, self.shell = plant, container, shell


class _Lineup:
    def __init__(self, cells):
        self.cells = cells


def test_place_lineup_orders_container_then_plant_then_cob_then_shell():
    """容器必须先在（游戏自己的要求）；南瓜最后盖。"""
    inj = _inj()
    lu = _Lineup([_Cell(1, 1, plant=47), _Cell(1, 2, plant=1, container=16),
                  _Cell(1, 3, plant=3, shell=10)])
    inj.wake_all = lambda: 0
    res = inj.place_lineup(lu, gap=0)
    kinds = [args[3] for _fn, args in inj.gate.calls]
    assert kinds == [16, 1, 3, 47, 10]      # 荷叶 -> 向日葵 -> 坚果 -> 炮 -> 南瓜
    assert res["placed"] == 5


def test_place_lineup_converts_1based_cells_to_0based_grid():
    """阵型数据是 1 基，游戏是 0 基——差一格是最容易犯的错。"""
    inj = _inj()
    inj.wake_all = lambda: 0
    inj.place_lineup(_Lineup([_Cell(3, 5, plant=1)]), gap=0)
    _fn, args = inj.gate.calls[0]
    assert (args[1], args[2]) == (4, 2)     # col-1=4 -> X, row-1=2 -> Y


def test_place_lineup_shell_is_not_skipped_by_occupancy():
    """南瓜本来就盖在别的植物上，不能因为"格子有人"跳过。"""
    inj = _inj()
    inj.wake_all = lambda: 0
    inj.place_lineup(_Lineup([_Cell(1, 1, plant=3, shell=10)]), gap=0)
    assert [a[3] for _f, a in inj.gate.calls] == [3, 10]


def test_place_lineup_skips_cells_that_already_have_plants():
    inj = _inj(_FakeReader(plants=[{"row": 0, "col": 0, "type": 1}]))
    inj.wake_all = lambda: 0
    res = inj.place_lineup(_Lineup([_Cell(1, 1, plant=1), _Cell(1, 2, plant=1)]), gap=0)
    assert res["placed"] == 1
    assert len(inj.gate.calls) == 1


def test_place_lineup_records_failures():
    inj = _inj(ret=0)          # AddPlant 一直返回 NULL
    inj.wake_all = lambda: 0
    res = inj.place_lineup(_Lineup([_Cell(1, 1, plant=1)]), gap=0)
    assert res["placed"] == 0 and len(res["failed"]) == 1


# --- 保护 ---------------------------------------------------------------------

def test_missing_hook_rva_refuses_to_construct():
    """版本档里没有 hook 点时必须直接拒绝，而不是拿 None 去算地址。"""
    import dataclasses

    prof = dataclasses.replace(
        REPLANTED, functions={k: v for k, v in REPLANTED.functions.items()
                              if k != "Board::Update"})
    reader = _FakeReader()
    reader.profile = prof
    with pytest.raises(GateError):
        Injector(reader)


def test_unknown_function_name_raises():
    inj = _inj()
    with pytest.raises(GateError):
        inj._fn("Board::NoSuchThing")


def test_no_base_refuses_to_construct():
    reader = _FakeReader()
    reader.base = None
    with pytest.raises(GateError):
        Injector(reader)
