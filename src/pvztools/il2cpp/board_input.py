"""Unity 版操作层：格子数学 + 屏幕坐标校正 + 模拟点击种植。

**为什么不远程调用游戏函数**（和原版后端的关键区别）：
原版是单线程 C++，pvztools 能冻结主循环再调 ``AddPlant``，安全。Unity 不行
—— ``Board::AddPlant`` 会走到 ``UnityEngine.Object.Instantiate`` /
``Transform.set_parent``，这些是**硬性主线程限定**；从外来线程调会在主线程
正在渲染时并发改场景图，导致延迟崩溃（``il2cpp_thread_attach`` 只能解决 GC
那一半，Unity 那一半无解）。

所以操作走 **SendInput 模拟点击**：点种子卡 → 点格子，游戏在**自己的主线程**
上完成全部逻辑。我们只负责"把鼠标点对地方"，风险等同于人手快速操作。

**坐标校正**：游戏把鼠标位置的棋盘坐标缓存在 ``Board.mPrevMouseX/Y``。移动
鼠标到已知屏幕点、读回棋盘坐标，即可解出 ``屏幕 = 原点 + k×棋盘`` 的仿射
变换。自校正、分辨率/DPI 无关、换机器也成立。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import List, Optional, Tuple

from .._win import sendinput as _si
from . import window as _win

__all__ = ["Calibration", "BoardInput", "grid_to_board"]

#: 背景类型 -> 行高与起始 y（与原版一致，实测于重植版）
#: 0/1 白天黑夜草地, 2/3 泳池, 4/5 屋顶
_ROW_GEOMETRY = {
    0: (100, 80), 1: (100, 80),
    2: (85, 80), 3: (85, 80),
    4: (85, 70), 5: (85, 70),
}
_ROOF_BACKGROUNDS = (4, 5)


def grid_to_board(row: int, col: int, background: int = 0) -> Tuple[float, float]:
    """格子（0 起）-> 棋盘像素坐标，等价于游戏的 ``GridToPixelX/Y``。

    x = col*80 + 40；y 按背景取行高；屋顶前 5 列有斜坡修正。
    """
    x = col * 80 + 40
    step, base = _ROW_GEOMETRY.get(int(background), (100, 80))
    y = row * step + base
    if int(background) in _ROOF_BACKGROUNDS and col < 5:
        y -= (5 - col) * 20
    return (float(x), float(y))


@dataclass(frozen=True)
class Calibration:
    """棋盘坐标 -> 屏幕坐标的仿射变换（等比）。"""

    ax: float
    kx: float
    ay: float
    ky: float
    residual: float = 0.0

    def to_screen(self, bx: float, by: float) -> Tuple[int, int]:
        return (int(round(self.ax + self.kx * bx)),
                int(round(self.ay + self.ky * by)))

    @property
    def uniform(self) -> bool:
        """kx 与 ky 应当接近（等比缩放）；差太多说明校正不可信。"""
        if not self.kx or not self.ky:
            return False
        return abs(self.kx - self.ky) / max(abs(self.kx), abs(self.ky)) < 0.02


class BoardInput:
    """给一个已附加的 Unity 版棋盘做坐标换算与点击操作。"""

    def __init__(self, reader, hwnd: Optional[int] = None) -> None:
        self.reader = reader
        self.profile = reader.profile
        self.proc = reader.proc
        self._hwnd = hwnd
        self.calibration: Optional[Calibration] = None

    # -- 窗口 ------------------------------------------------------------------
    @property
    def hwnd(self) -> Optional[int]:
        if self._hwnd is None:
            self._hwnd = _win.find_window_of_pid(self.proc.pid)
        return self._hwnd

    def ensure_foreground(self) -> bool:
        """SendInput 要求游戏在前台。"""
        h = self.hwnd
        if not h:
            return False
        if _win.is_foreground(h):
            return True
        try:
            from .._win import user32 as _u
            _u.focus_window(h)
        except Exception:  # noqa: BLE001
            _win.bring_to_foreground(h)
        time.sleep(0.25)
        return _win.is_foreground(h)

    # -- 读游戏状态 ------------------------------------------------------------
    def _mt_int(self, board_field: str) -> Optional[int]:
        """读 Board 上一个 ``MultiplayerType<int>`` 字段的主值。"""
        b = self.reader.board()
        off = self.profile.off("Board", board_field)
        if b is None or off is None:
            return None
        p = self.proc.u64(b + off)
        if not p:
            return None
        arr = self.proc.u64(p + self.profile.off("MultiplayerType", "m_values"))
        if not arr:
            return None
        return self.proc.i32(arr + self.profile.off("Array", "data"))

    def mouse_board(self) -> Optional[Tuple[int, int]]:
        """游戏认为鼠标当前所在的**棋盘坐标**（校正与验证的依据）。"""
        x = self._mt_int("mPrevMouseX")
        y = self._mt_int("mPrevMouseY")
        return None if x is None or y is None else (x, y)

    def background(self) -> int:
        b = self.reader.board()
        off = self.profile.off("Board", "mBackground")
        if b is None or off is None:
            return 0
        return self.proc.i32(b + off) or 0

    def seed_packets(self) -> List[dict]:
        """卡槽里的种子包：``[{slot, type, ready, cooldown}, ...]``。"""
        b = self.reader.board()
        if b is None:
            return []
        p = self.profile
        sb = self.proc.u64(b + p.off("Board", "mSeedBank"))
        if not sb:
            return []
        n = self.proc.i32(sb + p.off("SeedBank", "mNumPackets")) or 0
        arr = self.proc.u64(sb + p.off("SeedBank", "mSeedPackets"))
        if not arr:
            return []
        data = arr + p.off("Array", "data")
        sp = p.fields["SeedPacket"]
        out = []
        for k in range(min(n, 10)):
            el = self.proc.u64(data + 8 * k)
            if not el:
                continue
            cd = self.proc.i32(el + sp["mRefreshCounter"])
            out.append({
                "slot": k,
                "type": self.proc.i32(el + sp["mPacketType"]),
                "ready": cd == 0,
                "cooldown": cd,
                "cooldown_max": self.proc.i32(el + sp["mRefreshTime"]),
            })
        return out

    # -- 校正 ------------------------------------------------------------------
    def calibrate(self, points: Optional[List[Tuple[int, int]]] = None,
                  settle: float = 0.30) -> Optional[Calibration]:
        """移动鼠标到若干已知屏幕点、读回棋盘坐标，解出仿射变换。

        只移动鼠标、不点击。结束后把光标放回原处。需要游戏在前台。
        """
        if not _si.available() or not self.ensure_foreground():
            return None
        h = self.hwnd
        size = _win.client_size(h) if h else None
        if not size:
            return None
        cw, ch = size
        if points is None:
            # 取画面中部四点，避开边缘 UI
            points = [(int(cw * fx), int(ch * fy))
                      for fx, fy in ((0.33, 0.36), (0.60, 0.36),
                                     (0.60, 0.72), (0.82, 0.55))]
        origin = _si.cursor_pos()
        samples: List[Tuple[Tuple[int, int], Tuple[int, int]]] = []
        try:
            for sx, sy in points:
                _si.move_to(sx, sy)
                time.sleep(settle)
                bm = self.mouse_board()
                if bm is not None:
                    samples.append(((sx, sy), bm))
        finally:
            if origin:
                _si.set_cursor_pos(*origin)
        cal = _solve(samples)
        if cal is not None:
            self.calibration = cal
        return cal

    def ensure_calibrated(self) -> bool:
        if self.calibration is not None and self.calibration.uniform:
            return True
        return self.calibrate() is not None

    # -- 坐标换算 --------------------------------------------------------------
    def board_to_screen(self, bx: float, by: float) -> Optional[Tuple[int, int]]:
        if not self.ensure_calibrated():
            return None
        return self.calibration.to_screen(bx, by)

    def cell_to_screen(self, row: int, col: int) -> Optional[Tuple[int, int]]:
        bx, by = grid_to_board(row, col, self.background())
        return self.board_to_screen(bx, by)

    # -- 操作（模拟点击） ------------------------------------------------------
    def click_cell(self, row: int, col: int, *, verify: bool = True) -> bool:
        """点击一个格子。``verify`` 时先移动鼠标、用游戏回报的棋盘坐标核对落点。"""
        pt = self.cell_to_screen(row, col)
        if pt is None or not self.ensure_foreground():
            return False
        if verify:
            _si.move_to(*pt)
            time.sleep(0.06)
            got = self.mouse_board()
            want = grid_to_board(row, col, self.background())
            if got is None or abs(got[0] - want[0]) > 40 or abs(got[1] - want[1]) > 40:
                return False        # 落点不对，宁可不点
        return _si.click_at(*pt, restore=False)

    #: 卡槽在**客户区**里的相对位置（实测于 1920x1200：第 0 张中心 (236, 94)、
    #: 间距 114）。卡槽是 UI 层、**不在棋盘坐标系里**（用棋盘变换算会偏到界外），
    #: 所以按客户区比例定位。
    PACKET_X0_FRAC = 236.0 / 1920.0
    PACKET_DX_FRAC = 114.0 / 1920.0
    PACKET_Y_FRAC = 94.0 / 1200.0

    def packet_screen(self, slot: int) -> Optional[Tuple[int, int]]:
        """第 ``slot`` 张种子卡（0 起）的屏幕坐标。"""
        hwnd = self.hwnd
        if hwnd is None:
            return None
        size = _win.client_size(hwnd)
        if not size:
            return None
        cw, ch = size
        x = (self.PACKET_X0_FRAC + self.PACKET_DX_FRAC * int(slot)) * cw
        y = self.PACKET_Y_FRAC * ch
        return _win.client_to_screen(hwnd, x, y)

    def select_packet(self, slot: int) -> bool:
        """点选卡槽里第 ``slot`` 张种子卡（0 起）。成功后光标"拿着"该植物。"""
        if not self.ensure_foreground():
            return False
        pt = self.packet_screen(slot)
        if pt is None:
            return False
        return _si.click_at(*pt, settle=0.18, hold=0.07, restore=False)

    def cursor_state(self) -> Optional[dict]:
        """当前光标状态（是否"手里拿着某张卡"）。"""
        b = self.reader.board()
        if b is None:
            return None
        p = self.profile
        co = self.proc.u64(b + p.off("Board", "CursorObjects"))
        if not co:
            return None
        arr = self.proc.u64(co + p.off("MultiplayerType", "m_values"))
        if not arr:
            return None
        el = self.proc.u64(arr + p.off("Array", "data"))
        if not el:
            return None
        c = p.fields["CursorObject"]
        return {
            "seed_slot": self.proc.i32(el + c["mSeedBankIndex"]),
            "type": self.proc.i32(el + c["mType"]),
            "cursor_type": self.proc.i32(el + c["mCursorType"]),
        }

    def plant(self, row: int, col: int, slot: int, *, settle: float = 0.2,
              verify: bool = True) -> bool:
        """种一株：点卡槽 -> 点格子，游戏自己在主线程完成种植。

        ``verify`` 时读回植物列表确认目标格真的多了一株（闭环验证）。
        实测：点卡槽后 ``cursor_type`` 变 1(PlantFromBank)，点格子即种下、
        阳光按价扣除。
        """
        before = None
        if verify:
            before = {(p["row"], p["col"]) for p in self.reader.plants()}
        if not self.select_packet(slot):
            return False
        time.sleep(settle)
        st = self.cursor_state()
        if st is not None and st.get("cursor_type") == 0:
            return False              # 卡没选上（冷却中 / 阳光不够）
        if not self.click_cell(row, col, verify=False):
            return False
        time.sleep(settle)
        if not verify:
            return True
        after = {(p["row"], p["col"]) for p in self.reader.plants()}
        return (row, col) in after - before

    def packet_ready(self, slot: int) -> Optional[bool]:
        """该卡是否可用（充能完毕）。``mRefreshCounter == 0`` 即就绪。"""
        pkts = self.seed_packets()
        if slot < 0 or slot >= len(pkts):
            return None
        p = pkts[slot]
        cd = p.get("cooldown")
        return None if cd is None else cd <= 0

    def wait_packet(self, slot: int, timeout: float = 12.0,
                    poll: float = 0.15) -> bool:
        """等某张卡充能完毕。种子卡有冷却（豌豆射手 7.5s、坚果 30s…），
        连续用同一张卡必须等，否则点了也选不上。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            r = self.packet_ready(slot)
            if r is None:
                return False
            if r:
                return True
            time.sleep(poll)
        return False

    # -- 卡槽内容（内存写入，可随时换成任意植物） --------------------------------
    def set_packet_type(self, slot: int, plant_type: int) -> bool:
        """把第 ``slot`` 张卡换成指定植物（写内存）。

        实测：写进去的卡**可以正常选中并种植**——这让"卡槽只有 6 格"不再是
        布阵的限制，需要什么就临时换什么。需要 ``write=True`` 附加。
        """
        b = self.reader.board()
        if b is None or not getattr(self.proc, "writable", False):
            return False
        p = self.profile
        sb = self.proc.u64(b + p.off("Board", "mSeedBank"))
        if not sb:
            return False
        arr = self.proc.u64(sb + 0x78)
        n = self.proc.i32(sb + 0x70) or 0
        if not arr or slot < 0 or slot >= n:
            return False
        el = self.proc.u64(arr + p.off("Array", "data") + 8 * slot)
        if not el:
            return False
        return self.proc.write_i32(el + 0x80, int(plant_type))

    #: 玉米加农炮：二级植物，必须先在相邻两格种玉米投手再盖上去
    COB = 47
    KERNEL_PULT = 34

    #: **二级（升级）植物 -> 底座**。这些不能直接种，必须先种底座再盖上去；
    #: 直接点卡会选不上（实测：光标 ``cursor_type`` 保持 0）。
    UPGRADES = {
        40: 7,    # 机枪射手 <- 双发射手
        41: 1,    # 双子向日葵 <- 向日葵
        42: 10,   # 忧郁菇 <- 大喷菇
        43: 16,   # 香蒲 <- 荷叶
        44: 39,   # 冰瓜投手 <- 西瓜投手
        45: 31,   # 吸金磁 <- 磁力菇
        46: 21,   # 地刺王 <- 地刺
        47: 34,   # 玉米加农炮 <- 玉米投手（特殊：需相邻两格）
    }

    def plant_upgrade(self, row: int, col: int, upgrade_type: int, *,
                      timeout: float = 30.0) -> bool:
        """种一株二级植物：先种底座，再把升级卡盖上去。"""
        base = self.UPGRADES.get(int(upgrade_type))
        if base is None:
            return False
        if int(upgrade_type) == self.COB:
            slot_a = self._ready_slot(timeout)
            if slot_a is None:
                return False
            slot_b = (slot_a + 1) % max(1, len(self.seed_packets()))
            self.set_packet_type(slot_a, self.KERNEL_PULT)
            self.set_packet_type(slot_b, self.COB)
            time.sleep(0.2)
            return self.plant_cob(row, col, pult_slot=slot_a, cob_slot=slot_b,
                                  timeout=timeout)
        have = {(p["row"], p["col"]): p["type"] for p in self.reader.plants()}
        if have.get((row, col)) != base:
            slot = self._ready_slot(timeout)
            if slot is None or not self.set_packet_type(slot, base):
                return False
            time.sleep(0.15)
            if not self.plant(row, col, slot):
                return False
        slot = self._ready_slot(timeout)
        if slot is None or not self.set_packet_type(slot, int(upgrade_type)):
            return False
        time.sleep(0.15)
        if not self.select_packet(slot):
            return False
        time.sleep(0.35)
        st = self.cursor_state()
        if not st or st.get("cursor_type") == 0:
            return False
        self.click_cell(row, col, verify=False)
        time.sleep(0.7)
        for p in self.reader.plants():
            if (p["row"], p["col"]) == (row, col) and p["type"] == int(upgrade_type):
                return True
        return False

    def plant_cob(self, row: int, col: int, *, pult_slot: int, cob_slot: int,
                  timeout: float = 20.0) -> bool:
        """在 ``(row, col)``/``(row, col+1)`` 造一门玉米加农炮。

        流程与游戏机制一致：两格玉米投手 -> 选炮卡 -> 点左格升级。
        """
        for c in (col, col + 1):
            if not self.wait_packet(pult_slot, timeout):
                return False
            if not self.plant(row, c, pult_slot):
                # 已经有玉米投手也算达成
                cur = {(p["row"], p["col"]) for p in self.reader.plants()}
                if (row, c) not in cur:
                    return False
        if not self.wait_packet(cob_slot, timeout):
            return False
        if not self.select_packet(cob_slot):
            return False
        time.sleep(0.4)
        st = self.cursor_state()
        if not st or st.get("cursor_type") == 0:
            return False           # 炮卡选不上（底座不成对）
        self.click_cell(row, col, verify=False)
        time.sleep(0.8)
        for p in self.reader.plants():
            if (p["row"], p["col"]) == (row, col) and p["type"] == self.COB:
                return True
        return False

    # -- 发炮（运阵） -----------------------------------------------------------
    def cobs(self) -> List[dict]:
        """场上所有玉米加农炮：``[{row, col, ready}, ...]``（左格坐标）。"""
        out = []
        for p in self.reader.plants():
            if p.get("type") == self.COB:
                out.append({"row": p["row"], "col": p["col"],
                            "hp": p.get("hp")})
        return sorted(out, key=lambda c: (c["row"], c["col"]))

    def fire_cob(self, cob_row: int, cob_col: int,
                 target_row: int, target_col: float, *,
                 settle: float = 0.25) -> bool:
        """发一炮：点炮身 -> 点落点。由游戏自己在主线程执行。

        ``target_col`` 可以是小数（炮的落点是连续的，如 8.75）。
        """
        if not self.ensure_calibrated() or not self.ensure_foreground():
            return False
        cob = self.cell_to_screen(cob_row, cob_col)
        if cob is None:
            return False
        _si.click_at(*cob, settle=0.15, hold=0.06, restore=False)
        time.sleep(settle)
        bx, by = grid_to_board(target_row, 0, self.background())
        bx = float(target_col) * 80 + 40
        pt = self.board_to_screen(bx, by)
        if pt is None:
            return False
        _si.click_at(*pt, settle=0.15, hold=0.06, restore=False)
        time.sleep(settle)
        return True

    # -- 布阵 -------------------------------------------------------------------
    def _ready_slot(self, timeout: float = 30.0, poll: float = 0.2):
        """等到**任意一个**卡槽充能完毕，返回它的下标。

        冷却改不动（写 ``mRefreshCounter`` 会被游戏重置、写 ``mRefreshTime``
        也会被覆盖），但 6 个卡槽各自独立计时——轮换使用即可摊薄等待。
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for p in self.seed_packets():
                if p.get("ready"):
                    return p["slot"]
            time.sleep(poll)
        return None

    def place_lineup(self, lineup, *, on_event=None, timeout: float = 300.0,
                     skip_existing: bool = True, keep_clear: bool = False,
                     clear_interval: float = 1.0) -> dict:
        """按阵型布置整个阵。

        顺序：底座（荷叶/花盆）→ 普通植物 → 玉米加农炮 → 外壳（南瓜）。
        卡槽内容按需临时改写（内存），并轮换卡槽以摊薄冷却等待。
        返回 ``{"placed": n, "failed": [...], "seconds": s}``。
        """
        t0 = time.monotonic()
        # 布阵动辄一两分钟，期间僵尸会把刚种的啃掉。keep_clear 时**在同一条
        # 线程里**按间隔清场——绝不能开后台线程：内存层没有锁，两条线程同时
        # 读写同一个进程句柄会互相破坏（实测 22 格全灭）。
        last_clear = [0.0]

        def sweep():
            if not keep_clear:
                return
            now = time.monotonic()
            if now - last_clear[0] < clear_interval:
                return
            last_clear[0] = now
            try:
                self.reader.kill_zombies()
            except Exception:  # noqa: BLE001
                pass

        cells = list(getattr(lineup, "cells", ()))
        base, normal, cobs, shells = [], [], [], []
        for c in cells:
            if c.container is not None:
                base.append((c.row - 1, c.col - 1, int(c.container)))
            if c.plant is not None:
                if int(c.plant) == self.COB:
                    cobs.append((c.row - 1, c.col - 1))
                else:
                    normal.append((c.row - 1, c.col - 1, int(c.plant)))
            if c.shell is not None:
                shells.append((c.row - 1, c.col - 1, int(c.shell)))

        placed, failed = 0, []

        def emit(kind, **kw):
            if on_event:
                try:
                    on_event({"event": kind, **kw})
                except Exception:  # noqa: BLE001
                    pass

        # **开工前**就有的植物，只快照一次。不能每次重读场上植物：那样刚放下
        # 的荷叶/花盆会把自己那一格标成"已占"，导致本该种在它上面的植物被跳过
        # （泳池阵必踩）。
        preexisting = ({(p["row"], p["col"]) for p in self.reader.plants()}
                       if skip_existing else set())

        def do(row, col, ptype, tag):
            nonlocal placed
            if time.monotonic() - t0 > timeout:
                return False
            sweep()
            # 二级植物走升级流程（直接种会选不上卡）
            if int(ptype) in self.UPGRADES:
                if self.plant_upgrade(row, col, int(ptype)):
                    placed += 1
                    emit(tag, row=row, col=col, type=ptype)
                    return True
                failed.append((row, col, ptype, tag, "upgrade-failed"))
                return False
            if tag != "shell" and (row, col) in preexisting:
                return True                       # 开工前就有东西，跳过
            slot = self._ready_slot()
            if slot is None or not self.set_packet_type(slot, ptype):
                failed.append((row, col, ptype, tag, "no-slot"))
                return False
            time.sleep(0.15)
            if self.plant(row, col, slot):
                placed += 1
                emit(tag, row=row, col=col, type=ptype)
                return True
            failed.append((row, col, ptype, tag, "plant-failed"))
            return False

        for row, col, t in base:
            do(row, col, t, "base")
        for row, col, t in normal:
            do(row, col, t, "plant")
        for row, col in cobs:
            if time.monotonic() - t0 > timeout:
                break
            sweep()
            ps = self._ready_slot()
            cs = self._ready_slot()
            if ps is None:
                failed.append((row, col, self.COB, "cob", "no-slot"))
                continue
            cs = ps if cs is None else (cs if cs != ps else (ps + 1) % 6)
            self.set_packet_type(ps, self.KERNEL_PULT)
            self.set_packet_type(cs, self.COB)
            time.sleep(0.2)
            if self.plant_cob(row, col, pult_slot=ps, cob_slot=cs):
                placed += 1
                emit("cob", row=row, col=col)
            else:
                failed.append((row, col, self.COB, "cob", "cob-failed"))
        for row, col, t in shells:
            do(row, col, t, "shell")

        return {"placed": placed, "failed": failed,
                "seconds": round(time.monotonic() - t0, 1)}

    def plant_many(self, cells, *, gap: float = 0.15,
                   wait_cooldown: bool = True, timeout: float = 12.0) -> int:
        """批量种植 ``[(row, col, slot), ...]``；返回成功数。

        默认会**等待每张卡充能**——同一张卡连种时这是必需的（实测不等的话
        5 株只成得了 1 株）。
        """
        ok = 0
        for row, col, slot in cells:
            if wait_cooldown and not self.wait_packet(slot, timeout):
                continue
            if self.plant(row, col, slot):
                ok += 1
            time.sleep(gap)
        return ok


def _solve(samples) -> Optional[Calibration]:
    """从 ``[(屏幕, 棋盘), ...]`` 最小二乘解出等比仿射变换。"""
    if len(samples) < 2:
        return None
    xs = [(b[0], s[0]) for s, b in samples]
    ys = [(b[1], s[1]) for s, b in samples]

    def fit(pairs):
        n = len(pairs)
        sb = sum(p[0] for p in pairs)
        ss = sum(p[1] for p in pairs)
        sbb = sum(p[0] * p[0] for p in pairs)
        sbs = sum(p[0] * p[1] for p in pairs)
        den = n * sbb - sb * sb
        if abs(den) < 1e-9:
            return None
        k = (n * sbs - sb * ss) / den
        a = (ss - k * sb) / n
        return a, k

    fx, fy = fit(xs), fit(ys)
    if not fx or not fy:
        return None
    ax, kx = fx
    ay, ky = fy
    resid = 0.0
    for (sx, sy), (bx, by) in samples:
        resid = max(resid, abs(ax + kx * bx - sx), abs(ay + ky * by - sy))
    return Calibration(ax=ax, kx=kx, ay=ay, ky=ky, residual=resid)
