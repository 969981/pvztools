"""Tests for pvztools.schema.threats（威胁时刻表）。

数据出自《新轨道读本 5. 游刃有余》1.2~1.3；见 docs/research/xinguidao.md。
这些是**自己推波长**的原始依据，错一个数就会把整条节奏推歪，所以逐条钉住。
"""
import pytest

from pvztools.schema.threats import (
    THREATS,
    Threat,
    hard_floor,
    length_for,
    threats_for,
)


def test_moment_to_length_conversion():
    """表里存的是「时机」不是波长。

    原文：「实际列出的是时机，而非波长，波长需额外 +200 或补足至 601」。
    """
    assert length_for(550) == 750          # 550 + 200
    assert length_for(1628) == 1828
    assert length_for(342) == 601          # 542 < 601 -> 补到下限
    assert length_for(0) == 601


def test_slow_land_hard_floor_is_the_clown():
    """正文：「减速波完全无视小丑的最大波长为 11.5s」。"""
    cs, worst = hard_floor("slow", "land")
    assert cs == 1150 and worst.zombie == "小丑"


def test_fe_simplest_four_cob_worked_example():
    """原文算例：加速波想用 N，相关硬波长取小。

    「不让投篮出手的最大波长为 7.46s；保证小丑不会炸核的最大波长为 7.5s。
    因为 7.46 < 7.5，最短的硬波长为 7.46s」——我们按 +200 换算得 7.47 / 7.50，
    差 0.01 秒是原文对 546.x 的取整，不影响取小的结论。
    """
    byname = {(t.zombie, t.wave): t for t in THREATS}
    basket = byname[("投篮", "fast")]
    clown = byname[("小丑", "fast")]
    assert abs(basket.length_cs - 746) <= 1
    assert clown.length_cs == 750
    assert basket.length_cs < clown.length_cs


def test_lethal_threats_are_marked_hard():
    """致命伤害用硬波长——撑杆/海豚破阵、巨人锤击都得是 hard。"""
    names = {("撑杆", "对八列炮跳跃完毕"), ("海豚", "对八列跳跃完毕"),
             ("巨人", "对八列炮举锤")}
    lethal = [t for t in THREATS if (t.zombie, t.what) in names]
    # 「海豚对八列跳跃完毕」加速波、减速波各有一条，所以条数多于名字数
    assert {(t.zombie, t.what) for t in lethal} == names
    assert all(t.hard for t in lethal)


def test_non_lethal_threats_are_marked_soft():
    """非致命（扶梯蹭炮 / 投篮 / 矿工蹭底线里的蹭炮类）用软波长。"""
    soft = [t for t in THREATS if t.zombie == "扶梯"]
    assert soft and not any(t.hard for t in soft)


def test_threats_are_sorted_and_filtered():
    fast_land = threats_for("fast", "land")
    assert [t.moment_cs for t in fast_land] == sorted(t.moment_cs for t in fast_land)
    assert all(t.lane == "land" and t.wave == "fast" for t in fast_land)
    assert all(t.hard for t in threats_for("slow", hard_only=True))


def test_exclude_lets_a_lineup_ignore_irrelevant_zombies():
    """阵型里没有的威胁不该卡住波长——原文「其它僵尸纯属打酱油」。"""
    base, worst = hard_floor("fast", "land")
    assert worst.zombie == "舞王"
    relaxed, other = hard_floor("fast", "land", exclude=["舞王"])
    assert relaxed >= base and other.zombie != "舞王"


def test_bad_wave_kind_is_rejected():
    with pytest.raises(ValueError):
        threats_for("medium")


def test_only_keeps_the_zombies_actually_present():
    """``only`` 是常用形态：一关只出几种僵尸，不在场的不该卡波长。"""
    base, worst = hard_floor("fast", "land")
    assert worst.zombie == "舞王" and base == 601      # 全表最紧的是舞王
    cs, w = hard_floor("fast", "land", only=["小丑", "投篮"])
    assert w.zombie == "小丑" and cs == 750            # 投篮是软威胁，不参与
    with pytest.raises(ValueError):
        hard_floor("fast", "land", only=["蹦极"])      # 表里没有 -> 无从判定


def test_zombie_names_covers_the_table():
    from pvztools.schema.threats import zombie_names
    assert "舞王" in zombie_names() and "潜水" in zombie_names()
    assert "潜水" not in zombie_names(hard_only=True)  # 啃九列是软威胁
    assert set(zombie_names(hard_only=True)) <= set(zombie_names())


def test_lint_wave_too_long_needs_a_zombie_list():
    """没有僵尸清单就不该跑这条规则——否则一个不在场的舞王能判死每个加速波。"""
    from pvztools.schema.track.lint import lint
    from pvztools.schema.track.shorthand import parse_shorthand

    # 微调版邻C6u（《读本 3》3.5.2）
    t = parse_shorthand("C6u: I-PP | I-PP | N | PP (1983, 1983, 746, 746)")
    assert not [d for d in lint(t, scene="NE") if d.code == "WAVE_TOO_LONG"]

    # 投篮是软威胁，不参与硬波长
    assert not [d for d in lint(t, scene="NE", zombies=["投篮"])
                if d.code == "WAVE_TOO_LONG"]

    # 小丑：冰波 1983 > 减速波硬波长 1150，加速波 746 < 1150 不报
    hits = [d for d in lint(t, scene="NE", zombies=["小丑"])
            if d.code == "WAVE_TOO_LONG"]
    assert len(hits) == 2 and all(d.level == "info" for d in hits)
    assert "小丑" in hits[0].message

    # 舞王只卡加速波（601），于是四波全中
    assert len([d for d in lint(t, scene="NE", zombies=["小丑", "舞王"])
                if d.code == "WAVE_TOO_LONG"]) == 4
