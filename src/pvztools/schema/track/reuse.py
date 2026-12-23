"""炮的复用验证——《新轨道读本》第 3、4 章。

来源：《新轨道读本 3. 熟能生巧》3.2~3.5、《4. 渐入佳境》4.1（Crescebdo / 渐强）。
见 ``docs/research/xinguidao.md``。

三条原理，层层递进：

**循环复用原理**  场上 N 门炮编号 1..N，*顺次发射*、发完回到 1，这样用炮
永远是最优的（或最优之一）。证明很短：①比②③发射得早，所以也恢复得早；若
②可用则①必可用。因此不必考虑「人为固定某些 P 来自某些炮」的排法。

**复用验证通法**  由上，轨道里的**第 x 个 P 与第 x+N 个 P 必然来自同一门炮**，
而炮 CD 是 :data:`~pvztools.schema.timing.COB_CD`\ =3475cs，所以要求

    t[x+N] - t[x] >= 3475   对一切 x 成立

⚠️ 原文的警告值得照抄：**用炮的「生效时机」而不是「发射时机」计算**。

**循环推论**  循环节奏里 ``t[k+M] = t[k] + T``（M = 一循环内 P 的组数，
T = 循环总长），于是上式可以改写成只查相邻若干项的形式：T>3475 时等价于
「第 x 个与第 x+(M-N) 个 P 间隔 <= T-3475」，T<3475 时等价于「第 x 个与
第 x+(N-M) 个 P 间隔 >= 3475-T」。

本模块**不按 T 与 3475 的大小分情况**：直接把轨道看成由 ``t[k+M]=t[k]+T``
延拓出的无穷序列（:func:`effect_at`），再取 ``min(t[k+N]-t[k])``。这与通法
逐字等价，也自动涵盖循环推论的两半和它的「健全性检验」，不必写 if。

**单位由调用方决定，只要前后一致。** 原文两种都用过：讲解时按*组*简化
（「4炮打6个P」记作 N=2, M=3，一次齐发的 PP 算一组），而复用计算器按*单门炮*
计（一个 PP 占两行「运算量」）。复用窗口、炮数需求、复用效率在两种单位下自洽，
效率更是与单位无关（分子分母同乘 2）。:func:`cob_effect_times` 按**单门炮**
输出，与计算器一致。附加轨的 DD 同样占炮——它也是炮。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from ..timing import COB_CD
from .ast import KIND_COB, Track

__all__ = [
    "COB_CD",
    "NOMINAL_CD",
    "ReuseReport",
    "effect_at",
    "reuse_window",
    "groups_needed",
    "reuse_efficiency",
    "usage_gaps",
    "check_reuse",
    "cob_effect_times",
    "reuse_count",
    "i_series_param",
]

#: 玉米加农炮的**标称**冷却 36s。社区的复用效率都按它算，我们只在需要跟
#: 已发表数字对齐时用；判定复用是否成立一律用精确的 ``COB_CD`` = 3475。
NOMINAL_CD = 3600


def _check(effects: Sequence[int], cycle_cs: int) -> None:
    if not effects:
        raise ValueError("effects 不能为空")
    if cycle_cs <= 0:
        raise ValueError("cycle_cs 必须为正")
    if list(effects) != sorted(effects):
        raise ValueError("effects 必须按时间升序")
    if effects[0] < 0 or effects[-1] >= cycle_cs:
        raise ValueError("effects 必须落在 [0, cycle_cs) 内")


def effect_at(effects: Sequence[int], cycle_cs: int, k: int) -> int:
    """把一个循环的生效时机延拓成无穷序列：``t[k+M] = t[k] + T``。

    ``k`` 可以为负（往前一个循环）。这是本模块所有计算的地基。
    """
    q, r = divmod(k, len(effects))
    return effects[r] + q * cycle_cs


def reuse_window(effects: Sequence[int], cycle_cs: int,
                 groups: int) -> Tuple[int, int]:
    """**复用窗口**：复用最紧的那门炮的发射间隔，以及它是第几个 P（0 起）。

    即 ``min(t[k+N] - t[k])``。>= 3475 则该循环成立。名字取自原文的复用计算器
    （「复用窗口实际上就是所有上次使用和下次使用的值里取最小值」）。
    """
    _check(effects, cycle_cs)
    if groups < 1:
        raise ValueError("groups 至少为 1")
    best_k = 0
    best = None
    for k in range(len(effects)):
        gap = effect_at(effects, cycle_cs, k + groups) - effect_at(effects, cycle_cs, k)
        if best is None or gap < best:
            best, best_k = gap, k
    assert best is not None
    return best, best_k


def groups_needed(effects: Sequence[int], cycle_cs: int,
                  cd_cs: int = COB_CD) -> int:
    """**炮数需求**（按组）：使该循环成立的最少炮组数。

    复用窗口随组数单调不减，所以从 1 往上找第一个够用的即可。
    """
    _check(effects, cycle_cs)
    n = 1
    cap = len(effects) * (cd_cs // cycle_cs + 2)
    while n <= cap:
        if reuse_window(effects, cycle_cs, n)[0] >= cd_cs:
            return n
        n += 1
    raise ValueError("炮数需求超出上限，effects/cycle_cs 是否有误？")


def reuse_efficiency(n_effects: int, cycle_cs: int, cobs: int,
                     cd_cs: int = COB_CD) -> float:
    """**复用效率**（《读本 4》1.x）：每个 CD 周期内实发炮数与理论上限之比。

    ``(M * cd / T) / cobs``。这里 ``M``、``cobs`` 都按**门**计（不是组）。

    默认用精确 CD 3475。原文用标称的 36s，所以原文的百分比会略高——按 36s
    算，效率是可以超过 100% 的（这正是原文那个「拓展思考」的答案：真实 CD
    比 36s 短）；按 3475 算，100% 才是真正的天花板。要跟已发表数字对齐就传
    ``cd_cs=NOMINAL_CD``。
    """
    if cobs <= 0:
        raise ValueError("cobs 必须为正")
    if cycle_cs <= 0:
        raise ValueError("cycle_cs 必须为正")
    return (n_effects * cd_cs / cycle_cs) / cobs


def usage_gaps(effects: Sequence[int], cycle_cs: int,
               groups: int) -> List[Tuple[int, int]]:
    """每个 P 的（上次使用间隔, 下次使用间隔），对应复用计算器的两列。

    循环成立 <=> 所有值都 >= 3475。
    """
    _check(effects, cycle_cs)
    out = []
    for k in range(len(effects)):
        here = effect_at(effects, cycle_cs, k)
        prev = here - effect_at(effects, cycle_cs, k - groups)
        nxt = effect_at(effects, cycle_cs, k + groups) - here
        out.append((prev, nxt))
    return out


@dataclass(frozen=True)
class ReuseReport:
    """一次复用验证的完整结果。"""

    window_cs: int          # 复用窗口
    tightest: int           # 卡最紧的是第几个 P（0 起）
    groups_needed: int      # 炮数需求（组）
    groups: int             # 实际有几组
    cycle_cs: int
    n_effects: int          # 循环内 P 的组数 M

    @property
    def ok(self) -> bool:
        """复用是否成立。"""
        return self.window_cs >= COB_CD

    @property
    def slack_cs(self) -> int:
        """离 3475 还有多少余量（负数表示差多少）。"""
        return self.window_cs - COB_CD

    def efficiency(self, cd_cs: int = COB_CD) -> float:
        """复用效率。与单位无关——按组还是按门算，结果一样。"""
        return reuse_efficiency(self.n_effects, self.cycle_cs, self.groups, cd_cs)


def check_reuse(effects: Sequence[int], cycle_cs: int,
                groups: int) -> ReuseReport:
    """验证一个循环节奏的复用，返回 :class:`ReuseReport`。"""
    window, k = reuse_window(effects, cycle_cs, groups)
    return ReuseReport(
        window_cs=window,
        tightest=k,
        groups_needed=groups_needed(effects, cycle_cs),
        groups=groups,
        cycle_cs=cycle_cs,
        n_effects=len(effects),
    )


def cob_effect_times(track: Track) -> Tuple[List[int], int, int]:
    """从 :class:`Track` 抽出炮的生效时机、循环总长、缺时机的操作数。

    返回 ``(effects, cycle_cs, missing)``，**按单门炮**计：``PP`` 是一个
    ``count=2`` 的 ``Op``，会输出两个相同的时机——这与原文复用计算器的
    「运算量」列一致（那里一个 PP 也占两行）。因此 ``groups`` 参数要传阵型的
    **炮数**，不是组数。

    ``missing`` > 0 说明有炮操作没有 ``effect_cs``——简写轨道通常如此，此时
    结果不足以验证复用，需要先补上时机。
    """
    effects: List[int] = []
    missing = 0
    base = 0
    for wave in track.waves:
        halves = [wave.top] + ([wave.bottom] if wave.bottom else [])
        for half in halves:
            for op in half.ops:
                if op.kind != KIND_COB:
                    continue
                if op.effect_cs is None:
                    missing += 1
                    continue
                effects.extend([base + op.effect_cs] * max(1, op.count))
        if wave.length_cs is None:
            raise ValueError("波长缺失，无法确定循环总长")
        base += wave.length_cs
    return sorted(effects), base, missing


# --- I 系节奏（《读本 5》4.2~4.4）------------------------------------------

def reuse_count(n_cob_shots: int, cobs: int) -> int:
    """**正数/负数复用**：一次循环里实发炮数减阵型炮数（都按**门**计）。

    原文把两种复用方式分开命名：

    * **正数复用**：循环比 3475 长、P 数多于炮数——每次循环有若干炮用了多次。
    * **负数复用**：循环比 3475 短、P 数少于炮数——每次循环少用了若干炮。

    白昼才有负数复用的实际意义：冰可以透支，节奏规划更自由；夜间为了迎合卡
    CD 巴不得把循环拖到 50s 以上，缩到比 34.75s 还短「显得很荒唐」。

    >>> reuse_count(18, 16)   # PE 守全场十六炮 I6i：正数复用 2
    2
    >>> reuse_count(12, 14)   # DE 111 十五炮 I4i：负数复用 -2
    -2
    """
    return n_cob_shots - cobs


def i_series_param(wave_lengths: Sequence[int], cd_cs: int = COB_CD) -> int:
    """I 系连续冰波节奏的**参数**（``I4i`` 里的 4）。

    同一串操作既能记成 I4i 也能记成 I6i——「你也可以在 I4i 里加一波记作 I6i，
    或者在 I6i 里去掉一波记作 I4i」。原文为此立了约定：

        对于 I 系连续冰波节奏，以**最接近 3475 的循环节数量**确定参数。

    这样 I6i 必是正数复用、I4i 必是负数复用，交流时不致混淆。已知的两个例阵
    都是「参数 = 循环节数 × 2」：

    >>> i_series_param([1558, 1558])              # DE 水晶杯十炮
    4
    >>> i_series_param([1362, 1362, 1362])        # PE 守全场十六炮
    6

    ``wave_lengths`` 给一个循环节内各波的波长（连续冰波节奏里每波都是冰波）。
    """
    if not wave_lengths:
        raise ValueError("wave_lengths 不能为空")
    unit = sum(wave_lengths) // len(wave_lengths)
    if unit <= 0:
        raise ValueError("波长必须为正")
    best = min(range(1, 2 * cd_cs // unit + 3),
               key=lambda n: (abs(n * unit - cd_cs), n))
    return best * 2
