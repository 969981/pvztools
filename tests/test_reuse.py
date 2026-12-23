"""Tests for pvztools.schema.track.reuse（复用验证）。

数据出自《新轨道读本 3》3.2~3.5、《4》1.x；见 docs/research/xinguidao.md。
原文给了完整算例，这里逐个数字钉死——这是「能不能自己推节奏」的判据，
错一个数就会把成立/不成立判反。
"""
import random

import pytest

from pvztools.schema.timing import COB_CD
from pvztools.schema.track.reuse import (
    NOMINAL_CD,
    check_reuse,
    effect_at,
    groups_needed,
    reuse_efficiency,
    reuse_window,
    usage_gaps,
)

# 原文《读本 3》3.4.1 的两个算例。生效时机由原文给出的间隔累加而来。
JIAN_C7U_4 = ([0, 2400, 3500], 5400, 2)   # 4炮版间C7u：24s / 11s / 19s
JIAN_C7U_6 = ([0, 500, 2400, 3500], 5400, 3)  # 6炮版：5s / 19s / 11s / 19s


def test_four_cob_jian_c7u_fails():
    """原文：「P2→P4：11 + 19 = 30s，复用不成立」，故 4 炮版间C7u 不成立。"""
    rep = check_reuse(*JIAN_C7U_4)
    assert rep.window_cs == 3000 and not rep.ok
    assert rep.slack_cs == 3000 - COB_CD
    assert rep.tightest == 1          # 卡在 P2
    assert rep.groups_needed == 3     # 原文：多一组炮就成立


def test_six_cob_jian_c7u_holds_with_every_interval():
    """原文逐一验证的四个间隔：35s / 49s / 35s / 43s。"""
    rep = check_reuse(*JIAN_C7U_6)
    assert rep.ok and rep.window_cs == 3500
    assert [nxt for _, nxt in usage_gaps(*JIAN_C7U_6)] == [3500, 4900, 3500, 4300]


def test_tuned_lin_c6u_is_exactly_tight():
    """原文解不等式得冰波 x >= 1983；取等号时复用窗口应恰好等于 CD。

    微调版邻C6u：I-PP | I-PP | N | PP (1983, 1983, 746, 746)。
    """
    assert reuse_window([0, 1983, 3475], 5458, 2)[0] == COB_CD
    # 冰波再短 1cs 就垮
    assert reuse_window([0, 1982, 3474], 5456, 2)[0] < COB_CD


def test_usage_gaps_are_symmetric():
    """第 k 个 P 的「下次使用」等于第 k+N 个 P 的「上次使用」。"""
    effects, cycle, groups = JIAN_C7U_6
    gaps = usage_gaps(effects, cycle, groups)
    for k, (_, nxt) in enumerate(gaps):
        assert gaps[(k + groups) % len(gaps)][0] == nxt


@pytest.mark.parametrize("n_effects,cycle,cobs,expect", [
    (12, 5400, 8, 100),   # 《读本 4》P4 の怪异写法
    (8, 5000, 6, 96),     # 6 炮版 C8u
    (10, 5000, 8, 90),    # 另一 C8u：两门养老炮拉低了效率
])
def test_reuse_efficiency_matches_the_reader(n_effects, cycle, cobs, expect):
    """原文的复用效率按标称 36s 算，我们传 NOMINAL_CD 与之对齐。"""
    got = reuse_efficiency(n_effects, cycle, cobs, NOMINAL_CD)
    assert round(got * 100) == expect


def test_efficiency_ceiling_differs_by_which_cd():
    """原文「拓展思考」的答案：按 36s 算效率能超 100%，因为真实 CD 是 3475。

    换句话说只有用精确 CD，100% 才是真正的天花板。
    """
    nominal = reuse_efficiency(12, 5400, 8, NOMINAL_CD)
    exact = reuse_efficiency(12, 5400, 8, COB_CD)
    assert nominal == pytest.approx(1.0) and exact < 1.0
    # 一个刚好可行的循环：按标称算就破 100%
    assert reuse_efficiency(2, COB_CD, 2, NOMINAL_CD) > 1.0


def test_effect_at_extends_the_cycle_both_ways():
    e, T = [0, 1000, 2000], 3000
    assert effect_at(e, T, 3) == 3000 and effect_at(e, T, 4) == 4000
    assert effect_at(e, T, -1) == -1000


def test_matches_the_readers_case_split_formulation():
    """本模块不分 T≷3475 的情况；这里暴力验证它与原文的分情况写法等价。

    原文「完整的循环推论」：健全性检验 + T>3475 查第 x 与 x+(M-N) 个 P
    间隔 <= T-3475；T<3475 查第 x 与 x+(N-M) 个 P 间隔 >= 3475-T。
    """
    rng = random.Random(7)
    for _ in range(1500):
        T = rng.randint(700, 9000)
        M = rng.randint(1, 7)
        effects = sorted(rng.sample(range(0, T), min(M, T)))
        N = rng.randint(1, 9)
        mine = reuse_window(effects, T, N)[0] >= COB_CD
        if T >= COB_CD and M <= N:
            doc = True
        elif T < COB_CD and M >= N:
            doc = False
        elif T > COB_CD:
            d = M - N
            doc = all(effect_at(effects, T, k + d) - effect_at(effects, T, k)
                      <= T - COB_CD for k in range(len(effects)))
        else:
            d = N - M
            doc = all(effect_at(effects, T, k + d) - effect_at(effects, T, k)
                      >= COB_CD - T for k in range(len(effects)))
        assert mine is doc, (T, effects, N)


def test_window_is_monotone_in_cob_count():
    """炮越多复用越松——groups_needed 的二分/递增前提。"""
    effects, cycle, _ = JIAN_C7U_6
    windows = [reuse_window(effects, cycle, n)[0] for n in range(1, 9)]
    assert windows == sorted(windows)


def test_malformed_input_is_rejected():
    with pytest.raises(ValueError):
        reuse_window([], 5400, 2)
    with pytest.raises(ValueError):
        reuse_window([3500, 0], 5400, 2)        # 未排序
    with pytest.raises(ValueError):
        reuse_window([0, 5400], 5400, 2)        # 越出循环
    with pytest.raises(ValueError):
        reuse_window([0, 100], 5400, 0)         # 炮组数为 0
    with pytest.raises(ValueError):
        reuse_efficiency(4, 5400, 0)


# --- I 系节奏（《读本 5》4.2~4.4）------------------------------------------

def test_positive_and_negative_reuse():
    """原文两个例阵的复用数。"""
    from pvztools.schema.track.reuse import reuse_count
    assert reuse_count(18, 16) == 2      # PE 守全场十六炮 I6i：正数复用 2
    assert reuse_count(12, 14) == -2     # DE 111 十五炮 I4i：负数复用 -2


@pytest.mark.parametrize("lengths,param", [
    ([1558, 1558], 4),          # DE 水晶杯十炮 I4i
    ([1550, 1550], 4),          # DE 111 十五炮 I4i
    ([1362, 1362, 1362], 6),    # PE 守全场十六炮 I6i
])
def test_i_series_param_picks_the_segment_count_nearest_the_cd(lengths, param):
    """约定：以最接近 3475 的循环节数量确定参数，免得 I4i / I6i 混为一谈。"""
    from pvztools.schema.track.reuse import i_series_param
    assert i_series_param(lengths) == param


def test_crystal_cup_ten_cob_minimum_cycle():
    """原文：I4i 的 T 最小值是 3116，故最短冰波 1558。

    推法与原文不同——原文解 ``359 >= 3475 - T``，我们直接算复用窗口——结论
    应逐厘秒一致。359 是无伤减速尾炸的最大延迟（拦截计算器）。
    """
    def window(T):
        half = T // 2
        return reuse_window([0, 359, half, half + 359], T, 5)[0]

    assert window(3116) == COB_CD       # 恰好成立
    assert window(3115) < COB_CD        # 少 1cs 就垮


def test_i_series_rhythm_name_parses():
    from pvztools.schema.track.rhythm import parse_rhythm_name
    r = parse_rhythm_name("I4i")
    assert r.family == "I" and r.param == 4 and r.suffixes == ("i",)


def test_reproduces_the_readers_own_calculator():
    """《读本 3》BONUS TIP 里「复用计算器」截图的全部四项输出。

    这是最强的一条验证——对的是原文*工具*的输出，不是行文里的约数。
    截图（cv18135659_imgs/21.png）输入：波长 1450/1555/750/601/750，
    相对生效时机 [1250,1250] / [1355,1355] / [] / [278] / [550,550]，炮数 5。
    输出：周期 5106、运算量总数 7、炮数需求 6、复用窗口 3005。

    注意计算器按**单门炮**计，一个 PP 占两行运算量——本测试同此单位。
    """
    lengths = [1450, 1555, 750, 601, 750]
    relative = [[1250, 1250], [1355, 1355], [], [278], [550, 550]]
    effects, base = [], 0
    for length, rel in zip(lengths, relative):
        effects.extend(base + r for r in rel)
        base += length
    effects.sort()

    assert base == 5106                       # 周期
    assert len(effects) == 7                  # 运算量总数
    assert reuse_window(effects, base, 5)[0] == 3005   # 复用窗口
    assert groups_needed(effects, base) == 6           # 炮数需求（阵型只有 5）

    # 正文：「第四个运算量距上一次的使用间隔为3005（第六个运算量距下一次的
    # 使用间隔也是3005）」
    gaps = usage_gaps(effects, base, 5)
    assert gaps[3][0] == 3005 and gaps[5][1] == 3005


def test_cob_effect_times_counts_each_cannon():
    """``PP`` 是一个 count=2 的 Op，要出两个时机——与计算器的运算量列一致。"""
    from pvztools.schema.track.ast import HalfWave, Op, Track, Wave, KIND_COB
    from pvztools.schema.track.reuse import cob_effect_times

    pp = Op(symbol="PP", kind=KIND_COB, count=2, effect_cs=300)
    p = Op(symbol="P", kind=KIND_COB, count=1, effect_cs=100)
    track = Track(waves=(
        Wave(selector=(1,), top=HalfWave(ops=(pp,)), length_cs=1000),
        Wave(selector=(2,), top=HalfWave(ops=(p,)), length_cs=800),
    ))
    effects, cycle, missing = cob_effect_times(track)
    assert effects == [300, 300, 1100] and cycle == 1800 and missing == 0


def test_efficiency_is_unit_invariant():
    """按组算还是按门算，复用效率一样（分子分母同乘 2）。"""
    by_group = reuse_efficiency(4, 5400, 3)
    by_cob = reuse_efficiency(8, 5400, 6)
    assert by_group == pytest.approx(by_cob)
    assert check_reuse(*JIAN_C7U_6).efficiency() == pytest.approx(by_group)
