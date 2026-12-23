"""Unity 操作层纯逻辑测试（格子数学 / 仿射解算，不碰游戏、不动鼠标）。"""

from __future__ import annotations

import pytest

from pvztools.il2cpp.board_input import Calibration, _solve, grid_to_board


# --- 格子 -> 棋盘坐标（对照重植版实测：向日葵(0,0)=(40,80) 等） ---

def test_grid_x_matches_game_formula():
    """GridToPixelX: x = col*80 + 40（反汇编确认，实测一致）。"""
    for col in range(9):
        assert grid_to_board(0, col, 0)[0] == col * 80 + 40


def test_grid_y_lawn():
    """草地/黑夜：y = row*100 + 80。"""
    for bg in (0, 1):
        assert grid_to_board(0, 0, bg)[1] == 80
        assert grid_to_board(1, 0, bg)[1] == 180
        assert grid_to_board(4, 0, bg)[1] == 480


def test_grid_y_pool_uses_85():
    """泳池行高是 85 不是 100。"""
    for bg in (2, 3):
        assert grid_to_board(0, 0, bg)[1] == 80
        assert grid_to_board(1, 0, bg)[1] == 165
        assert grid_to_board(5, 0, bg)[1] == 505


def test_grid_y_roof_ramp():
    """屋顶前 5 列有斜坡：col<5 时 y 减 (5-col)*20。"""
    for bg in (4, 5):
        # 第 5 列起没有斜坡
        assert grid_to_board(0, 5, bg)[1] == 70
        assert grid_to_board(0, 8, bg)[1] == 70
        # 第 0 列斜坡最高
        assert grid_to_board(0, 0, bg)[1] == 70 - 100
        assert grid_to_board(0, 4, bg)[1] == 70 - 20


def test_grid_matches_measured_plants():
    """三株实测植物（草地）：(0,0)->(40,80) (0,1)->(120,80) (1,1)->(120,180)。"""
    assert grid_to_board(0, 0, 0) == (40.0, 80.0)
    assert grid_to_board(0, 1, 0) == (120.0, 80.0)
    assert grid_to_board(1, 1, 0) == (120.0, 180.0)


def test_unknown_background_falls_back_to_lawn():
    assert grid_to_board(1, 0, 99) == grid_to_board(1, 0, 0)


# --- 仿射解算 ---

def _mk(ax, kx, ay, ky, boards):
    return [((ax + kx * bx, ay + ky * by), (bx, by)) for bx, by in boards]


def test_solve_recovers_transform_exactly():
    samples = _mk(263.2, 1.2508, 155.7, 1.2536, [(40, 80), (360, 80), (680, 480)])
    cal = _solve(samples)
    assert cal is not None
    assert cal.ax == pytest.approx(263.2, abs=1e-6)
    assert cal.kx == pytest.approx(1.2508, abs=1e-9)
    assert cal.ay == pytest.approx(155.7, abs=1e-6)
    assert cal.ky == pytest.approx(1.2536, abs=1e-9)
    assert cal.residual < 1e-6


def test_solve_needs_two_points():
    assert _solve([]) is None
    assert _solve([((1, 2), (3, 4))]) is None


def test_solve_degenerate_points_return_none():
    """所有样本落在同一棋盘点（例如游戏没更新坐标）时不能瞎解。"""
    assert _solve([((10, 10), (5, 5)), ((99, 99), (5, 5))]) is None


def test_calibration_to_screen_rounds():
    cal = Calibration(ax=100.0, kx=2.0, ay=50.0, ky=2.0)
    assert cal.to_screen(10, 20) == (120, 90)
    assert cal.to_screen(10.4, 20.4) == (121, 91)  # 四舍五入


def test_calibration_uniform_flag():
    assert Calibration(0, 1.25, 0, 1.2536).uniform is True     # 等比
    assert Calibration(0, 1.25, 0, 2.0).uniform is False       # 明显不等比
    assert Calibration(0, 0.0, 0, 0.0).uniform is False        # 退化


def test_solve_is_least_squares_with_noise():
    """带噪声时仍应给出接近真值的解，并如实报告残差。"""
    samples = _mk(200.0, 1.5, 100.0, 1.5, [(0, 0), (100, 100), (200, 200)])
    (s, b) = samples[1]
    samples[1] = ((s[0] + 3.0, s[1]), b)      # 注入 3px 噪声
    cal = _solve(samples)
    assert cal.kx == pytest.approx(1.5, abs=0.05)
    assert cal.residual > 0.5                  # 残差如实反映噪声


# --- 卡槽屏幕定位 / 玉米炮常量 ---

class _FakeWin:
    """假的窗口模块：客户区 1920x1200，窗口在 (0,0)。"""
    @staticmethod
    def client_size(hwnd): return (1920, 1200)
    @staticmethod
    def client_to_screen(hwnd, x, y): return (int(round(x)), int(round(y)))


def _bi(monkeypatch):
    """构造一个只用于纯计算的 BoardInput（不碰游戏）。"""
    from pvztools.il2cpp import board_input as M
    monkeypatch.setattr(M, "_win", _FakeWin)
    obj = M.BoardInput.__new__(M.BoardInput)
    obj._hwnd = 1
    return obj


def test_packet_screen_matches_measured_layout(monkeypatch):
    """实测于 1920x1200：第 0 张 (236, 94)，间距 114。"""
    bi = _bi(monkeypatch)
    assert bi.packet_screen(0) == (236, 94)
    assert bi.packet_screen(1) == (350, 94)
    assert bi.packet_screen(5) == (806, 94)


def test_packet_screen_scales_with_client(monkeypatch):
    """换分辨率时按比例走，而不是写死像素。"""
    from pvztools.il2cpp import board_input as M

    class Half:
        @staticmethod
        def client_size(hwnd): return (960, 600)
        @staticmethod
        def client_to_screen(hwnd, x, y): return (int(round(x)), int(round(y)))

    monkeypatch.setattr(M, "_win", Half)
    bi = M.BoardInput.__new__(M.BoardInput)
    bi._hwnd = 1
    assert bi.packet_screen(0) == (118, 47)      # 236/2, 94/2


def test_packet_screen_no_window(monkeypatch):
    from pvztools.il2cpp import board_input as M

    class NoWin:
        @staticmethod
        def client_size(hwnd): return None
        @staticmethod
        def client_to_screen(hwnd, x, y): return (0, 0)

    monkeypatch.setattr(M, "_win", NoWin)
    bi = M.BoardInput.__new__(M.BoardInput)
    bi._hwnd = 1
    assert bi.packet_screen(0) is None


def test_cob_constants():
    """玉米加农炮是二级植物，底座是玉米投手（与原版枚举一致）。"""
    from pvztools.il2cpp.board_input import BoardInput
    from pvztools.schema.enums import PlantType
    assert BoardInput.COB == int(PlantType.COB_CANNON) == 47
    assert BoardInput.KERNEL_PULT == int(PlantType.KERNEL_PULT) == 34
