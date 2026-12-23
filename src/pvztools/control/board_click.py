"""按行列 / 槽号点击 —— 数值化的场地与卡片操作。

对标零度小工具 TSV 的「场地点击（填行、列）」与「卡片点击（槽号，0 为铲子）」
（见 ``docs/research/tool-feature-survey.md``）。

几何早就有了：:mod:`pvztools.control.grid` 管格子到像素，
:mod:`pvztools.control.chooser` 管卡槽到像素。缺的一直是把它们合起来的**一个
公开入口**——`place_lineup` 走的是远程调用，`chooser` 只管选卡界面，想「点第 3
路第 8 列」或者「点第 2 张卡」得自己拼坐标。拼错了不会报错，只会点歪，
所以这件事值得有唯一一处实现。

坐标全是**逻辑坐标**（游戏内部 800×600），DPI 与窗口缩放由
``window.click_logical`` 负责。行列**从 1 开始**，和 lineup / CLI 一致；
槽号沿用 TSV 的约定：``1..n`` 是卡片，``0`` 是铲子。
"""
from __future__ import annotations

from typing import Any, Optional, Tuple

from .chooser import CARD_H, CARD_W, bank_packet_xy
from .grid import grid_to_pixel_x, grid_to_pixel_y, rows_of_scene

__all__ = ["SHOVEL_XY", "cell_point", "slot_point", "BoardClicker"]

#: 铲子在卡槽右边，位置不随卡槽数变化（``Board::DrawShovel``）。
SHOVEL_XY = (704, 8 + CARD_H // 2)


def cell_point(scene: int, row: int, col: int, high_ground: bool = False) -> Tuple[int, int]:
    """格子中心的逻辑坐标。行列 1 基。

    越界直接抛 ``ValueError``——点到场地外面是静默失败，最难查。
    """
    rows = rows_of_scene(scene)
    if not 1 <= row <= rows:
        raise ValueError("row %d 超出场地范围 1..%d" % (row, rows))
    if not 1 <= col <= 9:
        raise ValueError("col %d 超出 1..9" % col)
    return (int(grid_to_pixel_x(col)),
            int(grid_to_pixel_y(scene, col, row, high_ground)))


def slot_point(slot: int, slots: int) -> Tuple[int, int]:
    """卡槽中心的逻辑坐标。``slot`` 1 基；``0`` 是铲子（``slots`` 此时不参与）。"""
    if slot == 0:
        return SHOVEL_XY
    if not 1 <= slot <= slots:
        raise ValueError("slot %d 超出 1..%d（0 = 铲子）" % (slot, slots))
    return bank_packet_xy(slot - 1, slots)


class BoardClicker:
    """把行列 / 槽号翻成点击。

    ``window`` 只需要有 ``click_logical(x, y)``。``slots`` 是当前卡槽数；
    留空则每次操作时向 ``observer.seeds()`` 现问，因为卡槽数会变（改卡槽数量、
    模仿者），拿旧值会点到隔壁那张卡。
    """

    def __init__(self, window: Any, scene: int, *,
                 observer: Any = None, slots: Optional[int] = None) -> None:
        self.window = window
        self.scene = int(scene)
        self.observer = observer
        self._slots = slots

    def slots(self) -> int:
        if self._slots is not None:
            return self._slots
        if self.observer is None:
            raise ValueError("不知道卡槽数：给 slots= 或者给 observer=")
        return len(self.observer.seeds())

    # --- 单步 ---------------------------------------------------------------
    def cell(self, row: int, col: int, high_ground: bool = False) -> Tuple[int, int]:
        """点一个格子，返回点到的逻辑坐标。"""
        x, y = cell_point(self.scene, row, col, high_ground)
        self.window.click_logical(x, y)
        return x, y

    def card(self, slot: int) -> Tuple[int, int]:
        """点一张卡（``0`` = 铲子），返回点到的逻辑坐标。"""
        x, y = slot_point(slot, self.slots() if slot else 0)
        self.window.click_logical(x, y)
        return x, y

    def shovel(self) -> Tuple[int, int]:
        return self.card(0)

    # --- 组合 ---------------------------------------------------------------
    def plant(self, slot: int, row: int, col: int,
              high_ground: bool = False) -> Tuple[Tuple[int, int], Tuple[int, int]]:
        """选卡再落格。``slot`` 为 0 时就是铲掉这一格。"""
        return self.card(slot), self.cell(row, col, high_ground)

    def dig(self, row: int, col: int, high_ground: bool = False):
        """铲掉一格（铲子 + 格子）。"""
        return self.plant(0, row, col, high_ground)
