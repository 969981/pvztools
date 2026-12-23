"""Tests for pvztools.control.board_click（按行列 / 槽号点击）。"""
import pytest

from pvztools.control.board_click import (
    SHOVEL_XY,
    BoardClicker,
    cell_point,
    slot_point,
)
from pvztools.control.chooser import bank_packet_xy
from pvztools.control.grid import grid_to_pixel_x, grid_to_pixel_y

DE, PE, RE = 0, 2, 4


class FakeWindow:
    def __init__(self):
        self.clicks = []

    def click_logical(self, x, y, **kw):
        self.clicks.append((x, y))
        return x, y


class FakeObserver:
    def __init__(self, n):
        self.n = n

    def seeds(self):
        return [None] * self.n


def test_cell_point_matches_the_grid_formulas():
    for scene in (DE, PE, RE):
        for row in (1, 3):
            for col in (1, 5, 9):
                assert cell_point(scene, row, col) == (
                    int(grid_to_pixel_x(col)), int(grid_to_pixel_y(scene, col, row)))


def test_cell_point_rejects_out_of_range():
    """点到场地外面是静默失败，最难查，所以直接拒绝。"""
    with pytest.raises(ValueError, match="row"):
        cell_point(DE, 6, 1)          # 前院只有 5 路
    cell_point(PE, 6, 1)              # 泳池有 6 路
    with pytest.raises(ValueError, match="col"):
        cell_point(PE, 1, 10)
    with pytest.raises(ValueError, match="col"):
        cell_point(PE, 1, 0)


def test_pool_has_six_rows_and_roof_slopes():
    """场地差异不能被抹平：泳池 6 路，屋顶前 4 列有坡度。"""
    assert cell_point(PE, 6, 1)[1] > cell_point(PE, 5, 1)[1]
    flat = cell_point(RE, 1, 9)[1]
    sloped = cell_point(RE, 1, 1)[1]
    assert sloped != flat


def test_slot_point_zero_is_the_shovel():
    assert slot_point(0, 10) == SHOVEL_XY
    assert slot_point(1, 7) == bank_packet_xy(0, 7)
    assert slot_point(7, 7) == bank_packet_xy(6, 7)


def test_slot_point_rejects_out_of_range():
    with pytest.raises(ValueError, match="slot"):
        slot_point(8, 7)
    with pytest.raises(ValueError, match="slot"):
        slot_point(-1, 7)


def test_slot_geometry_shifts_with_bank_size():
    """卡槽数变了坐标就变——拿旧值会点到隔壁那张卡。"""
    assert slot_point(3, 7) != slot_point(3, 9)


def test_clicker_cell_and_card():
    w = FakeWindow()
    c = BoardClicker(w, PE, slots=8)
    assert c.cell(2, 8) == cell_point(PE, 2, 8)
    assert c.card(3) == slot_point(3, 8)
    assert w.clicks == [cell_point(PE, 2, 8), slot_point(3, 8)]


def test_clicker_plant_is_card_then_cell():
    w = FakeWindow()
    c = BoardClicker(w, DE, slots=6)
    card, cell = c.plant(2, 3, 7)
    assert w.clicks == [card, cell]
    assert card == slot_point(2, 6)
    assert cell == cell_point(DE, 3, 7)


def test_clicker_dig_uses_the_shovel():
    w = FakeWindow()
    c = BoardClicker(w, DE, slots=6)
    c.dig(1, 1)
    assert w.clicks[0] == SHOVEL_XY


def test_clicker_asks_the_observer_for_a_live_slot_count():
    """卡槽数会变（改数量、模仿者），所以默认现问而不是缓存。"""
    obs = FakeObserver(7)
    c = BoardClicker(FakeWindow(), PE, observer=obs)
    assert c.card(7) == slot_point(7, 7)
    obs.n = 9
    assert c.card(7) == slot_point(7, 9)


def test_clicker_without_slots_or_observer_refuses():
    c = BoardClicker(FakeWindow(), PE)
    with pytest.raises(ValueError, match="卡槽数"):
        c.card(1)
    # 铲子不需要知道卡槽数
    assert c.shovel() == SHOVEL_XY
