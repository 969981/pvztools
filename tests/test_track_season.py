"""Tests for pvztools.schema.track.season（20 波展开 + 冰账）。

验收向量取自植吧 sqrt_7《时间计算器》的算例截图（见
docs/research/tool-feature-survey.md）：循环 1738/1737，起手 601，
W9/W19 收尾 5245，W20 6000 —— 该表的「总时间 42081」与「产冰 16」是硬数字。
"""
import pytest

from pvztools.schema.track.season import (
    WAVES_PER_LEVEL,
    SeasonConfig,
    expand_season,
)
from pvztools.schema.track.shorthand import parse_shorthand

#: 《时间计算器》截图里 W1..W20 的波长
CALC_LENGTHS = [601, 601, 1738, 1737, 1738, 1737, 1738, 1737, 5245,
                601, 601, 1738, 1737, 1738, 1737, 1738, 1737, 1738, 5245,
                6000]


def test_matches_the_reference_calculator_total():
    """总时间 = W0 + Σ(W1..W20)，必须命中 42081。"""
    assert len(CALC_LENGTHS) == WAVES_PER_LEVEL
    plan = expand_season(parse_shorthand("I-PP|I-PP"),
                         SeasonConfig(ice_slots=2, ice_initial=2),
                         lengths=CALC_LENGTHS)
    assert plan.total_cs == 42081
    assert plan.total_cs == 599 + sum(CALC_LENGTHS)


def test_matches_the_reference_calculator_ice_production():
    """2 个存冰位、CD 5000cs，整关 42081cs 攒出 16 冰。"""
    plan = expand_season(parse_shorthand("I-PP|I-PP"),
                         SeasonConfig(ice_slots=2, ice_initial=2),
                         lengths=CALC_LENGTHS)
    assert plan.ice_produced == 16
    # 最后一波（5245cs 之后的 6000cs）里长出来的那两个这一关用不上
    assert plan.ice_produced_usable == 14


def test_ice_deficit_is_detected():
    """每波都用冰的节奏，2 个存冰位撑不住 —— 必须报透支而不是默默算完。"""
    plan = expand_season(parse_shorthand("I-PP|I-PP"),
                         SeasonConfig(ice_slots=2, ice_initial=2),
                         lengths=CALC_LENGTHS)
    assert not plan.feasible
    assert plan.deficits[0] == 3          # 开局 2 冰撑到 W2，W3 就见底
    assert any(d.code == "ICE_DEFICIT" for d in plan.issues)


def test_feasible_rhythm_keeps_a_positive_bank():
    plan = expand_season(parse_shorthand("I-PP|PP"),
                         SeasonConfig(ice_slots=2, ice_initial=2),
                         lengths=CALC_LENGTHS)
    assert plan.feasible and not plan.deficits
    assert plan.ice_used == 10
    assert all(w.ice_left >= 0 for w in plan.waves)


def test_stagger_and_simultaneous_have_the_same_long_run_rate():
    """同时存冰 50 秒 2 冰、交替存冰 25 秒 1 冰 —— 速率相同，颗粒不同。"""
    track = parse_shorthand("PP|PP")
    a = expand_season(track, SeasonConfig(ice_slots=2, stagger=False),
                      lengths=CALC_LENGTHS)
    b = expand_season(track, SeasonConfig(ice_slots=2, stagger=True),
                      lengths=CALC_LENGTHS)
    assert a.ice_produced == b.ice_produced
    # 但交替在中途更早到手：同时存冰要等满 CD 才一次出两个
    early = [w for w in b.waves if w.no == 2][0].ice_left
    assert early >= [w for w in a.waves if w.no == 2][0].ice_left


def test_flags_are_w10_and_w20():
    plan = expand_season(parse_shorthand("PP|PP"), lengths=CALC_LENGTHS)
    assert [w.no for w in plan.waves if w.is_flag] == [10, 20]


def test_default_fixed_lengths_fill_tails_from_config():
    """不给整关波长时，W9/W19 用收尾长度、W20 用结束长度，其余走循环。"""
    plan = expand_season(parse_shorthand("PP|PP (1738|1737)"))
    by = {w.no: w for w in plan.waves}
    assert by[9].length_cs == 5245 and by[19].length_cs == 5245
    assert by[20].length_cs == 6000
    assert by[1].length_cs == 1738 and by[2].length_cs == 1737


def test_missing_length_is_reported_not_guessed():
    plan = expand_season(parse_shorthand("PP|PP"))   # 没有波长
    assert any(d.code == "MISSING_LENGTH" for d in plan.issues)
    assert any(w.length_cs is None for w in plan.waves)


def test_entry_offset_rotates_the_cycle():
    plan = expand_season(parse_shorthand("PP|I-PP (601|1738)"),
                         SeasonConfig(entry=2), lengths=CALC_LENGTHS)
    assert plan.waves[0].cycle_index == 1


def test_rejects_wrong_length_count():
    with pytest.raises(ValueError, match="20 entries"):
        expand_season(parse_shorthand("PP|PP"), lengths=[601] * 19)


# --- 对《新轨道读本 3. 熟能生巧》3.3~3.5 的复核 -----------------------------
# 原文 cv17264380；要点见 docs/research/xinguidao.md §3。

def test_fixed_part_matches_the_reader():
    """固定部分 = 起手 + w9 + w19 + w20 ≈ 171 秒。"""
    from pvztools.schema.track.season import (DEFAULT_OPENING_CS, DEFAULT_TAIL_CS,
                                              DEFAULT_FINAL_CS)
    fixed = DEFAULT_OPENING_CS + 2 * DEFAULT_TAIL_CS + DEFAULT_FINAL_CS
    assert DEFAULT_TAIL_CS == 5245          # 读本：w9/w19 最长 52.45 秒
    assert DEFAULT_FINAL_CS == 6000         # 读本：w20 最长 60 秒
    assert 17080 <= fixed <= 17100          # 读本：170.9 ≈ 171 秒


def test_fixed_length_waves_still_run_the_cycle_ops():
    """覆盖波长 ≠ 这一波什么都不做。

    读本 3.5 明说「默认 w9、w19 为减速波」——它们照样用冰。早先
    ``fixed_lengths`` 里的波连操作也被丢掉，ch4 全程只数出 17 次用冰，
    而读本算的是 19（w1~w8 + w10~w18 共 17，加上 w9、w19）。
    """
    plan = expand_season(parse_shorthand("I-PP|I-PP (18,18)"))
    assert plan.ice_used == 19
    by_no = {w.no: w for w in plan.waves}
    assert by_no[9].ice_used == 1 and by_no[19].ice_used == 1
    assert by_no[9].length_cs == 5245       # 波长仍被覆盖
    assert by_no[20].ice_used == 0          # w20 打完就结束，默认不再用冰


def test_stagger_reproduces_the_readers_ice_count():
    """读本的「平均 25 秒产一冰」= 交替存冰模型。

    同时存冰按「每 50 秒出一批 2 个」整批取整，477 秒只算 9 批 = 18 个；
    交替存冰每 25 秒出一个，得 19 个 —— 后者才对得上读本的 19.08。
    """
    from pvztools.schema.track.season import SeasonConfig
    t = parse_shorthand("I-PP|I-PP (18,18)")
    assert expand_season(t, SeasonConfig(stagger=True)).ice_produced == 19
    assert expand_season(t, SeasonConfig(stagger=False)).ice_produced == 18


def test_reader_worked_examples_on_ice_balance():
    """读本 3.4 的两个算例：18 秒能玩，17.5 秒入不敷出。"""
    from pvztools.schema.track.season import SeasonConfig
    cfg = SeasonConfig(stagger=True)
    ok = expand_season(parse_shorthand("I-PP|I-PP (18,18)"), cfg)
    bad = expand_season(parse_shorthand("I-PP|I-PP (17.5,17.5)"), cfg)
    assert 47600 <= ok.total_cs <= 47800        # 读本 477 秒
    assert 46700 <= bad.total_cs <= 46900       # 读本 468.5 秒
    assert ok.balanced and not bad.balanced


def test_balanced_and_feasible_answer_different_questions():
    """总量平衡 ≠ 每次要用时手上真有。

    ch4 每波 18 秒必然中途透支（18 秒用一个、25 秒才产一个），靠 w9/w19
    两个 52.45 秒长波回血；读本认这是可行的。所以 ``balanced`` 为真而
    ``feasible`` 为假，两者不能合并成一个判据。
    """
    from pvztools.schema.track.season import SeasonConfig
    plan = expand_season(parse_shorthand("I-PP|I-PP (18,18)"),
                         SeasonConfig(stagger=True))
    assert plan.balanced is True
    assert plan.feasible is False
    assert plan.max_overdraft > 0


def test_slow_wave_floor_reproduces_the_readers_table():
    """《新轨道读本 3》3.5「减速波长表」15 个格子逐一复核。

    这张表是整套冰账模型的交叉验证：固定部分 171 秒、交替存冰 25 秒一冰、
    w9/w19 计入用冰——三条假设错任何一条，整张表都会偏。
    容差 1cs：读本按起手 600 算，我们用 599（《时间计算器》的 W0）。
    """
    from pvztools.schema.track.season import (READER_SLOW_WAVE_TABLE,
                                              slowest_wave_floor)
    checked = 0
    for fast, (no_ice20, ice20) in READER_SLOW_WAVE_TABLE.items():
        for use20, want in ((0, no_ice20), (1, ice20)):
            if want is None:
                continue
            assert abs(slowest_wave_floor(fast, use20) - want) < 1.0, (fast, use20)
            checked += 1
    assert checked == 15


def test_slow_wave_floor_matches_the_worked_examples():
    """正文两处手推的数：临界 17.8 秒、练习答案 11.2 秒。"""
    from pvztools.schema.track.season import slowest_wave_floor
    assert 1780 < slowest_wave_floor(0, 0) < 1795        # 17.8 秒
    assert 1115 < slowest_wave_floor(7, 1) < 1128        # 11.2 秒


def test_slow_wave_floor_rejects_impossible_fast_wave_count():
    from pvztools.schema.track.season import slowest_wave_floor
    with pytest.raises(ValueError):
        slowest_wave_floor(18)


def test_final_cs_is_a_calibrated_convention_not_the_game_constant():
    """DEFAULT_FINAL_CS = 6000 是规划约定，且是被减速波长表校准出来的。

    游戏里 w20 相关的常数是 FINAL_WAVE_COUNTDOWN = 5500（倒计时到淡出）；
    6000 表达的是另一个量（w20 排轨道时可算多长）。这条测试钉住的是：
    **换成 5500 会让读本减速波长表的复现从 0.6cs 崩到 50cs**，
    所以不要为了「贴合源码」去改它。
    """
    from pvztools.schema.track.season import (
        DEFAULT_FINAL_CS, DEFAULT_TAIL_CS, READER_SLOW_WAVE_TABLE,
        SeasonConfig, slowest_wave_floor,
    )

    def worst_deviation(final_cs):
        cfg = SeasonConfig(fixed_lengths={9: DEFAULT_TAIL_CS,
                                          19: DEFAULT_TAIL_CS, 20: final_cs})
        out = 0.0
        for fast, (no_ice, with_ice) in READER_SLOW_WAVE_TABLE.items():
            for ice, want in ((0, no_ice), (1, with_ice)):
                if want is None:
                    continue
                out = max(out, abs(slowest_wave_floor(fast, ice, cfg) - want))
        return out

    assert DEFAULT_FINAL_CS == 6000
    assert worst_deviation(6000) < 1.0        # 逐格吻合
    assert worst_deviation(5500) > 20.0       # 改成"源码值"反而崩
