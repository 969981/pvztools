"""IL2CPP 后端测试：用假进程内存验证指针链/校验/缓存(不需要游戏)。"""

from __future__ import annotations

import struct

from pvztools.il2cpp.profile import REPLANTED, PROFILES
from pvztools.il2cpp.reader import BoardReader, detect_profile


class FakeProc:
    """字典模拟内存的假 Process64。"""
    def __init__(self):
        self.pid = 999
        self.closed = False
        self.mem = {}          # addr -> bytes
        self.scan_targets = {}  # klass value -> [addrs]

    def put_u64(self, addr, val): self.mem[addr] = struct.pack("<Q", val & (2**64-1))
    def put_i32(self, addr, val): self.mem[addr] = struct.pack("<i", val)
    def put_u8(self, addr, val): self.mem[addr] = bytes([val & 0xFF])

    def u64(self, addr):
        d = self.mem.get(addr); return struct.unpack("<Q", d)[0] if d and len(d) >= 8 else None
    def i32(self, addr):
        d = self.mem.get(addr); return struct.unpack("<i", d[:4])[0] if d and len(d) >= 4 else None
    def f32(self, addr):
        d = self.mem.get(addr); import struct as _s; return _s.unpack('<f', d[:4])[0] if d and len(d) >= 4 else None
    def u8(self, addr):
        d = self.mem.get(addr); return d[0] if d else None
    def module_base(self, name): return (0x140000000, 0x1000000)
    def scan_qword(self, needle, **kw): return self.scan_targets.get(needle, [])


def _build_level_memory():
    """造一份"在关卡里、阳光=50"的内存布局。"""
    p = FakeProc()
    base = 0x140000000
    board_klass = 0xAAAA0000
    mpsun_klass = 0xBBBB0000
    sun_klass = 0xCCCC0000
    # TypeInfo 槽
    p.put_u64(base + REPLANTED.ti("Board"), board_klass)
    p.put_u64(base + REPLANTED.ti("MultiplayerType<Sun>"), mpsun_klass)
    p.put_u64(base + REPLANTED.ti("Sun"), sun_klass)
    # Board 实例
    board = 0x200000000
    p.put_u64(board, board_klass)                       # 首字段=类指针
    # 字段
    fo = REPLANTED.fields["Board"]
    p.put_i32(board + fo["mLevel"], 9)
    p.put_i32(board + fo["mCurrentWave"], 3)
    p.put_i32(board + fo["mNumWaves"], 20)
    p.put_i32(board + fo["mSunCountDown"], 610)
    p.put_u8(board + fo["mPaused"], 0)
    # sun 链: Board→mSunMoney→m_values[0]→Sun.Amount
    msun = 0x300000000
    p.put_u64(board + fo["mSunMoney"], msun)
    p.put_u64(msun, mpsun_klass)                        # 交叉验证用
    arr = 0x400000000
    p.put_u64(msun + REPLANTED.off("MultiplayerType", "m_values"), arr)
    sun_obj = 0x500000000
    p.put_u64(arr + REPLANTED.off("Array", "data"), sun_obj)
    p.put_u64(sun_obj, sun_klass)
    p.put_i32(sun_obj + REPLANTED.off("Sun", "Amount"), 50)
    p.scan_targets[board_klass] = [0x111, board]        # 一个假的+真的
    # 假候选:类指针对但 mSunMoney 不对
    p.put_u64(0x111, board_klass)
    p.put_u64(0x111 + fo["mSunMoney"], 0)
    return p, board


def test_detect_profile():
    assert detect_profile("Replanted.exe") is REPLANTED
    assert detect_profile("replanted.exe") is REPLANTED
    assert detect_profile("notagame.exe") is None


def test_reads_sun_and_state():
    p, board = _build_level_memory()
    r = BoardReader(p, REPLANTED)
    assert r.board() == board          # 扫描+验证定位到真 Board
    assert r.sun == 50
    assert r.level == 9
    assert r.wave == 3
    assert r.total_waves == 20
    assert r.sun_countdown == 610
    assert r.paused is False
    assert r.in_level() is True


def test_board_cached_after_first_scan():
    p, board = _build_level_memory()
    r = BoardReader(p, REPLANTED)
    assert r.board() == board
    # 破坏 scan_targets:若还走缓存就仍能拿到
    p.scan_targets[0xAAAA0000] = []
    assert r.board() == board          # 缓存有效,不重扫


def test_rescan_when_board_freed():
    p, board = _build_level_memory()
    r = BoardReader(p, REPLANTED)
    assert r.board() == board
    # Board 被释放:首字段不再是类指针 -> 缓存失效 -> 重扫(这次扫不到)
    p.put_u64(board, 0)
    p.scan_targets[0xAAAA0000] = []
    assert r.board() is None
    assert r.in_level() is False


def test_not_in_level_when_no_board():
    p = FakeProc()
    p.put_u64(0x140000000 + REPLANTED.ti("Board"), 0xAAAA0000)
    r = BoardReader(p, REPLANTED)
    assert r.board() is None
    assert r.sun is None
    assert r.snapshot()["in_level"] is False


def test_profile_has_core_offsets():
    for f in ("mSunMoney", "mLevel", "mCurrentWave", "mNumWaves", "mSunCountDown"):
        assert REPLANTED.off("Board", f) is not None
    assert REPLANTED.ti("Board") == 0x4CA88B8
    assert "Board::AddPlant" in REPLANTED.functions


class WFakeProc(FakeProc):
    def __init__(self):
        super().__init__()
        self.writable = True
        self.writes = []
    def write_i32(self, addr, val):
        self.put_i32(addr, val); self.writes.append((addr, val)); return True


def test_set_sun_writes_correct_address():
    p, board = _build_level_memory()
    wp = WFakeProc(); wp.mem = p.mem; wp.scan_targets = p.scan_targets
    r = BoardReader(wp, REPLANTED)
    assert r.sun == 50
    addr = r.sun_addr()
    assert r.set_sun(9990) is True
    assert wp.writes == [(addr, 9990)]
    assert r.sun == 9990   # 读回一致


def test_sun_addr_none_when_no_board():
    p = FakeProc()
    p.put_u64(0x140000000 + REPLANTED.ti("Board"), 0xAAAA0000)
    r = BoardReader(p, REPLANTED)
    assert r.sun_addr() is None
    assert r.set_sun(1) is False


def _add_pool(p, board, board_field, cls, items):
    """在假内存里挂一个 DataArray<T>,items=[(field_offset:value,...dict), ...]。"""
    from pvztools.il2cpp.profile import REPLANTED as R
    klass = {"Plant": 0xDDDD0000, "Zombie": 0xEEEE0000}[cls]
    p.put_u64(0x140000000 + R.ti(cls), klass)
    fo = R.fields["Board"]
    da = R.fields["DataArray"]
    dataarray = 0x600000000 + hash(cls) % 0x1000 * 0x10000
    p.put_u64(board + fo[board_field], dataarray)
    arr = dataarray + 0x100000
    p.put_u64(dataarray + da["m_list"], arr)
    p.put_i32(dataarray + da["m_count"], len(items))
    p.put_i32(arr + R.off("Array", "max_length"), 1024)
    data = arr + R.off("Array", "data")
    for i, fields in enumerate(items):
        obj = 0x700000000 + i * 0x1000 + hash(cls) % 0x100 * 0x100000
        p.put_u64(data + i * da["item_stride"], obj)   # mItem
        p.put_u64(obj, klass)                            # klass 校验
        for off, val, kind in fields:
            (p.put_i32 if kind == "i" else p.put_u8)(obj + off, val)
    return dataarray


def test_read_plants():
    p, board = _build_level_memory()
    R = REPLANTED
    po = R.fields["Plant"]
    _add_pool(p, board, "m_plants", "Plant", [
        [(po["mRow"], 0, "i"), (po["mPlantCol"], 0, "i"), (po["mSeedType"], 1, "i"),
         (po["mPlantHealth"], 300, "i"), (po["mPlantMaxHealth"], 300, "i"), (po["mDead"], 0, "b")],
        [(po["mRow"], 1, "i"), (po["mPlantCol"], 1, "i"), (po["mSeedType"], 0, "i"),
         (po["mPlantHealth"], 250, "i"), (po["mPlantMaxHealth"], 300, "i"), (po["mDead"], 0, "b")],
    ])
    r = BoardReader(p, R)
    pls = r.plants()
    assert len(pls) == 2
    assert pls[0] == {"row": 0, "col": 0, "type": 1, "hp": 300, "max_hp": 300, "dead": False}
    assert pls[1]["type"] == 0 and pls[1]["hp"] == 250


def test_dead_plants_filtered():
    p, board = _build_level_memory()
    R = REPLANTED; po = R.fields["Plant"]
    _add_pool(p, board, "m_plants", "Plant", [
        [(po["mRow"], 0, "i"), (po["mPlantCol"], 0, "i"), (po["mSeedType"], 1, "i"),
         (po["mPlantHealth"], 300, "i"), (po["mPlantMaxHealth"], 300, "i"), (po["mDead"], 1, "b")],
    ])
    r = BoardReader(p, R)
    assert r.plants() == []                      # 死的被过滤
    assert len(r.plants(include_dead=True)) == 1


def test_read_zombies():
    p, board = _build_level_memory()
    R = REPLANTED; zo = R.fields["Zombie"]
    _add_pool(p, board, "m_zombies", "Zombie", [
        [(zo["mRow"], 2, "i"), (zo["mZombieType"], 0, "i"), (zo["mBodyHealth"], 270, "i"),
         (zo["mDead"], 0, "b")],
    ])
    r = BoardReader(p, R)
    zs = r.zombies()
    assert len(zs) == 1
    assert zs[0]["row"] == 2 and zs[0]["type"] == 0 and zs[0]["hp"] == 270
