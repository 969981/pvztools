"""Tests for 拦截阵中协调减速红眼的三种手法（《新轨道读本 4》第 4 章）。

背景：拦截阵要求**巨人状态一致**。连续减速波的冰变奏（ch4、C6i 等）没这问题，
但 ch5/ch6/C6u~C9u 里「减速波 → 加速波」的片段必然存在，于是场上会同时出现
减速三血红和原速四血红，投掷小鬼的时长对不齐就崩了。

三种解法：**瞬杀**（多发几炮直接秒掉减速三血红）、**统拦**（把冰波拖长，
等减速效果过去再统一拦截）、**连拦**（`PD | BD`，把三血红打成两血，
让它提前投完小鬼）。
"""
import pytest

from pvztools.schema.timing import (
    GIANT_SPAWN_COVER_CS,
    ICE_SLOW_DURATION,
    SLOW_INTERCEPT_DELAY_CS,
    unified_intercept_ok,
)


def test_me_thirteen_cob_is_exactly_at_the_boundary():
    """原文例阵 ME 十三炮 S5：冰波 17s + 加速波 3s 激活 = 恰好 20s。"""
    assert unified_intercept_ok(1700, 300)
    assert not unified_intercept_ok(1699, 300)      # 差 1cs 就不成立
    assert 1700 + 300 == ICE_SLOW_DURATION          # 统拦的门槛就是减速时长


def test_short_ice_waves_cannot_use_unified_intercept():
    """统拦对冰波长度有硬性要求；ch6 的 12s 冰波够不着，只能走连拦。"""
    assert not unified_intercept_ok(1200, 300)      # ch6
    assert not unified_intercept_ok(1546, 300)      # DE 神5 的短冰波


def test_continuous_intercept_numeric_coincidence():
    """连拦成立的根据：225-20 = 205，与减速拦截延迟 220 非常接近。

    原文让读者观察 -200 / 20 / 225 三个时机——正是这个巧合使得减速波把
    三血红打成两血后，加速波的激活炮刚好能接上拦截。
    """
    assert GIANT_SPAWN_COVER_CS == 225
    assert SLOW_INTERCEPT_DELAY_CS == 220
    assert abs((GIANT_SPAWN_COVER_CS - 20) - SLOW_INTERCEPT_DELAY_CS) <= 15


@pytest.mark.parametrize("ice_cs,act_cs,ok", [
    (2000, 0, True),      # 光冰波就够 20s
    (1900, 100, True),
    (1100, 900, True),    # 激活得晚也能凑够
    (1000, 999, False),
])
def test_unified_intercept_is_a_sum(ice_cs, act_cs, ok):
    assert unified_intercept_ok(ice_cs, act_cs) is ok
