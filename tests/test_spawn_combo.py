"""Tests for 出怪组合分类（《新轨道读本 3》第 4 章）。

分类的用处很实际：**热过渡通常只用在慢速关**，用在变速关或快速关容易意外
刷新翻车。所以这几条判定直接关系到能不能用某个操作。
"""
import pytest

from pvztools.schema.enums import ZombieType as Z
from pvztools.schema.spawn_combo import (
    BLAZING,
    FAST,
    GIGA_SHIFT_THRESHOLD,
    RUSHERS,
    SHIFTING,
    SLOW,
    TANKS,
    classify_combo,
    hot_transition_safe,
)


def test_the_four_tanks_and_five_rushers():
    """原文点名的两组：四大乌龟、五大脆皮。"""
    assert TANKS == {Z.GIGA_GARGANTUAR, Z.GARGANTUAR, Z.BUCKETHEAD, Z.SCREEN_DOOR}
    assert RUSHERS == {Z.DANCING, Z.POGO, Z.JACK_IN_THE_BOX,
                       Z.DOLPHIN_RIDER, Z.LADDER}
    assert len(TANKS) == 4 and len(RUSHERS) == 5
    assert not (TANKS & RUSHERS)


def test_tanks_are_the_top_four_by_hp_contribution():
    """独立复算：用源码的权重×血量排序，前四名应正好是四大乌龟。

    权重取 ``gZombieDefs.mPickWeight`` 并套上无尽的调整
    （``spawn::get_spawn_weight``：普僵 ->400，路障 ->1000，红眼 ->1000）。
    数据见 docs/research/enum-tables.md。
    """
    # (僵尸, 总血量 = body+helm+shield, 基础权重)
    table = [
        (Z.ZOMBIE, 270, 4000), (Z.CONEHEAD, 640, 4000),
        (Z.POLE_VAULTING, 500, 2000), (Z.BUCKETHEAD, 1370, 3000),
        (Z.NEWSPAPER, 420, 1000), (Z.SCREEN_DOOR, 1370, 3500),
        (Z.FOOTBALL, 1670, 2000), (Z.DANCING, 500, 1000),
        (Z.SNORKEL, 270, 2000), (Z.ZOMBONI, 1350, 2000),
        (Z.BOBSLED, 570, 2000), (Z.DOLPHIN_RIDER, 500, 1500),
        (Z.JACK_IN_THE_BOX, 500, 1000), (Z.BALLOON, 270, 2000),
        (Z.DIGGER, 370, 1000), (Z.POGO, 500, 1000),
        (Z.BUNGEE, 450, 1000), (Z.LADDER, 1000, 1000),
        (Z.CATAPULT, 850, 1500), (Z.GARGANTUAR, 3000, 1500),
        (Z.GIGA_GARGANTUAR, 6000, 6000),
    ]
    endless = {Z.ZOMBIE: 400, Z.CONEHEAD: 1000, Z.GIGA_GARGANTUAR: 1000}
    ranked = sorted(table, key=lambda r: -(r[1] * endless.get(r[0], r[2])))
    assert {z for z, _, _ in ranked[:4]} == TANKS
    # 橄榄球血量贡献排第五，但因为「快」被原文归为中间派，不算乌龟
    assert ranked[4][0] == Z.FOOTBALL and Z.FOOTBALL not in TANKS


@pytest.mark.parametrize("zombies,kind", [
    ((Z.GIGA_GARGANTUAR, Z.GARGANTUAR, Z.BUCKETHEAD), SLOW),      # 红白同出
    ((Z.GIGA_GARGANTUAR, Z.SCREEN_DOOR), SHIFTING),               # 有红无白
    ((Z.GARGANTUAR, Z.CONEHEAD), SLOW),                           # 只有白眼
    ((Z.BUCKETHEAD, Z.CONEHEAD, Z.ZOMBIE), FAST),                 # 无巨人
    ((Z.DANCING, Z.POGO, Z.JACK_IN_THE_BOX,
      Z.DOLPHIN_RIDER, Z.LADDER), BLAZING),                       # 几乎全员脆皮
])
def test_combo_kinds(zombies, kind):
    assert classify_combo(zombies).kind == kind


def test_shifting_level_is_flagged_unstable():
    """变速关：变速前像慢速关、变速后像快速关，整体非常不稳定。"""
    info = classify_combo([Z.GIGA_GARGANTUAR, Z.ZOMBONI])
    assert info.refresh_is_unstable and not info.refresh_is_slow
    assert str(GIGA_SHIFT_THRESHOLD) in info.reason


def test_giga_cap_is_a_ramp_not_a_fixed_fifty():
    """原文说「累积 50 只」，源码里其实是线性斜坡，50 只是天花板。

    非旗帜波 TodAnimateCurve(10, 110, 1 -> 50, LINEAR)。
    """
    from pvztools.schema.spawn_combo import (
        GIGA_PICK_WEIGHT, GIGA_RAMP_END, GIGA_RAMP_START, giga_cap_for,
    )
    assert giga_cap_for(0) == 1                     # 斜坡起点之前
    assert giga_cap_for(GIGA_RAMP_START) == 1
    assert giga_cap_for(GIGA_RAMP_END) == GIGA_SHIFT_THRESHOLD
    assert giga_cap_for(999) == GIGA_SHIFT_THRESHOLD    # 封顶后不再涨
    # 单调不减
    caps = [giga_cap_for(f) for f in range(0, 130, 5)]
    assert caps == sorted(caps)
    # 旗帜波是另一条曲线 (14, 100)，到 100 就满了
    assert giga_cap_for(100, flag_wave=True) == GIGA_SHIFT_THRESHOLD
    assert giga_cap_for(100) < GIGA_SHIFT_THRESHOLD
    # 未达上限时红眼按 1000 抽，不是表值 6000
    assert GIGA_PICK_WEIGHT == 1000


def test_hot_transition_only_on_slow_levels():
    """原文的忠告：热过渡通常只用在慢速关，切记。"""
    ok, _ = hot_transition_safe([Z.GIGA_GARGANTUAR, Z.GARGANTUAR])
    assert ok
    for combo in ([Z.GIGA_GARGANTUAR], [Z.BUCKETHEAD], [Z.DANCING, Z.POGO]):
        safe, why = hot_transition_safe(combo)
        assert not safe and "风险" in why


def test_classify_accepts_raw_ids():
    """spawn_allowed 读回来常是裸 int。"""
    assert classify_combo([32, 23]).kind == SLOW
    with pytest.raises(ValueError):
        classify_combo([999])


def test_describe_ends_with_the_classification_line():
    """``pvztools read spawn`` 末行直接给出关卡类型与热过渡建议。"""
    from pvztools.model.types import SpawnList
    from pvztools.observe.spawn import describe

    slow = SpawnList(waves=tuple([(0, 2, 4, 23, 32)] + [()] * 19))
    line = describe(slow).splitlines()[-1]
    assert line.startswith("关卡类型: 慢速关") and "热过渡: 可用" in line

    shifting = SpawnList(waves=tuple([(0, 2, 6, 32)] + [()] * 19))
    line = describe(shifting).splitlines()[-1]
    assert "变速关" in line and "热过渡: 有风险" in line
