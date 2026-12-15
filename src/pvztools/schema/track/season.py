"""把一个循环节奏摊成一整关 20 波，并算冰的收支。

对标植吧 sqrt_7 的《时间计算器》（Excel 宏，见
``docs/research/tool-feature-survey.md``）：输入「循环」（每波波长）与几个
收尾/存冰选项，输出 W1..W20 的完整波长表、每波**剩余冰**、总时间与产耗冰。

为什么需要这一层：``expand.py`` 只把**一个循环**摊成动作。但一关是 20 波、
两面旗（W10 与 W20 是大波），而且**起手与收尾不循环**——W1/W10 前面没有上一波
的红眼压力，W9/W19/W20 后面没有下一波要接。真正决定一个节奏能不能打完 2F 的，
往往不是循环本身，而是**冰够不够**：冰卡 CD 5000cs 是硬的，存冰位有限，
循环里每多用一次冰，收尾就少一次。

术语（沿用社区叫法）：

* **F / 旗** —— 一面旗 10 波，一关 2F = 20 波，W10 与 W20 是大波。
* **存冰** —— 提前种下寒冰菇囤着不用。``simultaneous``（同时存冰）是一批一批
  地攒：``slots`` 个坑同时种、同时好，每 CD 出 ``slots`` 个；``stagger``
  （交替存冰）是错开种，每 ``CD / slots`` 出一个。两者**长期速率相同**，
  差别在颗粒度——交替更平滑，同时更容易在某一波正好卡住。
* **透支** —— 某一波要用冰时手里没有。这是节奏不成立的直接判据。

模型的边界：本模块只做**账**，不判断冰的落点或时机是否合理，也不知道垫材、
灰烬这些其他资源。波长从轨道来，W0/收尾/大波的长度是可配的默认值而不是定理。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Optional, Sequence, Tuple

from ..timing import CARD_CD
from ..enums import PlantType
from .ast import KIND_ICE, Diagnostic, Track

__all__ = [
    "WAVES_PER_FLAG",
    "WAVES_PER_LEVEL",
    "SeasonConfig",
    "SeasonWave",
    "SeasonPlan",
    "expand_season",
]

#: 一面旗 10 波，一关两面旗。
WAVES_PER_FLAG = 10
WAVES_PER_LEVEL = 2 * WAVES_PER_FLAG

#: 开局倒计时（W1 之前）。《时间计算器》记为 W0 = 599。
#: 与源码一致：``Board::InitZombieWaves`` (0x0040e010) 在
#: ``IsSurvivalMode() && stage >= 1`` 分支下置 600（首波最早 -599）。
#: ⚠️ 无尽**第 1 关**（stage 0）与冒险模式是 1800，不适用本值。
DEFAULT_OPENING_CS = 599
#: 收尾波（W9 / W19）——下一波是大波，可以拖得很长把炮 CD 转回来。
#: 5245 = (4500-5) + 750，见 ``timing.HUGE_WAVE_MAX_LEN``。
DEFAULT_TAIL_CS = 5245
#: 最后一波（W20）打完就结束，没有下一波要接。
#:
#: ⚠️ **这是规划约定，不是游戏常数。** 反编译里与 w20 有关的唯一数值是
#: ``timing.FINAL_WAVE_COUNTDOWN`` = 5500（w20 刷出 → 倒计时 → ``FadeOutLevel``），
#: 全库 grep ``6000`` 在波长上下文零命中。6000 来自《时间计算器》的冰账模型，
#: 表达的是「w20 在排轨道时可以算多长」，与「关卡淡出倒计时」不是同一个量。
#:
#: **它是被验证过的**：``599 + 2*5245 + 6000 = 17089cs ≈ 171s`` 这个固定部分，
#: 配合交替存冰模型，把《新轨道读本 3》3.5 的减速波长表 15 格全部复现，最大偏差
#: 0.6cs；若改成 5500，最大偏差会跳到 50cs。所以**不要为了「贴合源码」把它改成
#: 5500**——那会破坏一个已逐格验证的结果。见 tests/test_track_season.py。
DEFAULT_FINAL_CS = 6000


@dataclass(frozen=True)
class SeasonConfig:
    """摊平一关时的可调项。默认值取自《时间计算器》的算例，不是定理。"""

    ice_slots: int = 2  # 存冰位
    ice_initial: int = 2  # 开局手里的冰
    ice_cd_cs: int = CARD_CD[PlantType.ICE_SHROOM]
    stagger: bool = False  # True = 交替存冰
    opening_cs: int = DEFAULT_OPENING_CS
    #: 波号 -> 固定波长，覆盖循环给出的值。默认把 W9/W19 当收尾、W20 当结束。
    fixed_lengths: Dict[int, int] = field(
        default_factory=lambda: {9: DEFAULT_TAIL_CS, 19: DEFAULT_TAIL_CS,
                                 20: DEFAULT_FINAL_CS})
    #: 循环从第几波切入（《时间计算器》的「切入」）。1 = 从循环第一波开始。
    entry: int = 1
    #: 这些波**不执行循环里的操作**（波长仍按 ``fixed_lengths``）。
    #:
    #: 覆盖波长 ≠ 这一波什么都不做。《新轨道读本 3》3.5 明说「**默认 w9、w19
    #: 为减速波**」——它们照样用冰。早先把 ``fixed_lengths`` 里的波一律当成
    #: 无操作，ch4 全程只数出 17 次用冰，而读本算的是 19（17 + w9 + w19）。
    #: W20 打完就结束，读本的算例里也写「w20 不可再额外用冰了」，故默认只跳过它。
    skip_ops: FrozenSet[int] = frozenset({WAVES_PER_LEVEL})


@dataclass(frozen=True)
class SeasonWave:
    no: int  # 1..20
    length_cs: Optional[int]
    start_cs: int  # 相对开局的绝对时刻
    cycle_index: Optional[int]  # 来自循环的第几波（0 基）；固定波长为 None
    ice_used: int
    ice_left: int
    is_flag: bool  # W10 / W20


@dataclass(frozen=True)
class SeasonPlan:
    waves: Tuple[SeasonWave, ...]
    total_cs: int
    #: 整关一共攒出多少冰（到 ``total_cs`` 为止）——对应《时间计算器》的「产冰」。
    ice_produced: int
    #: 其中在**最后一波开始前**就已到手、真正能用上的部分。两者之差是最后
    #: 一波期间才长出来、这一关注定用不上的冰。
    ice_produced_usable: int
    ice_used: int
    ice_initial: int
    #: 出现透支的波号；非空即这个节奏在给定存冰条件下打不完 2F。
    deficits: Tuple[int, ...]
    issues: Tuple[Diagnostic, ...] = ()

    @property
    def feasible(self) -> bool:
        return not self.deficits

    @property
    def balanced(self) -> bool:
        """**总量**上冰够不够——《新轨道读本 3》3.3 的判据。

        读本明说「默认所有透支的冰都应在当前选卡内恢复」，据此只要求
        *一次选卡的用冰数 ≤ 产冰数*，不管中途是否短暂见底：快波段
        （如 ch4 每波 18 秒，25 秒才产一冰）必然透支，靠 w9/w19 那两个
        52.45 秒的长波回血。

        这和 :attr:`feasible` 是**两个不同的问题**：这里问「长期跑得下去吗」，
        那里问「每一次要用冰的时候手上真有吗」。规划节奏时看这个，
        排具体操作时看那个。
        """
        return self.ice_produced >= self.ice_used

    @property
    def max_overdraft(self) -> int:
        """中途最深透支了几个冰（0 = 全程没见底）。"""
        return max((-w.ice_left for w in self.waves), default=0)

    @property
    def ice_left(self) -> int:
        """打完最后一波时手里还剩几个冰（按可用产出算，不含最后一波长出来的）。"""
        return self.waves[-1].ice_left if self.waves else self.ice_initial


#: 《新轨道读本 3》3.5「减速波长表」——按加速波数查**最短**减速波平均波长（cs）。
#: 行 = w1~w8 与 w10~w18 内的加速波总数（默认加速波 6 秒）；
#: 列 = w20 用不用冰。默认 w9/w19 算减速波（也要用冰）。
#:
#: 原文给了同一张表的两种标法，数字完全一致，可互相印证：
#:   * 「加速波数 × w20用不用冰」
#:   * 「首代数（首0~首7）× 尾1/尾0」——尾1 = 尾部有一个代奏 = w20 不用冰
#:
#: 这张表是 :func:`slowest_wave_floor` 的原始出处，留在这里作为回归基准：
#: 固定部分 171 秒、交替存冰 25 秒一冰、w9/w19 计入用冰——三条假设错任何一条
#: 整张表都对不上（实测 15 个格子全中，最大差 0.6cs，来自起手 599 vs 600）。
READER_SLOW_WAVE_TABLE: Dict[int, Tuple[Optional[float], float]] = {
    0: (1789.4, 1936.5), 1: (1707.4, 1863.7), 2: (1614.5, 1781.2),
    3: (1508.3, 1686.9), 4: (1385.7, 1578.1), 5: (1242.8, 1451.1),
    6: (1073.8, 1301.1), 7: (None, 1121.1),
}

#: 动态部分的波数：w1~w8 加 w10~w18。
DYNAMIC_WAVES = 17
#: 默认加速波长度（读本：加速波均取 6 秒）。
FAST_WAVE_CS = 600


def slowest_wave_floor(fast_waves: int = 0, ice_on_final: int = 0,
                       config: Optional[SeasonConfig] = None) -> float:
    """冰能收支平衡的**最短**减速波平均波长（cs）。

    低于这个值就必然入不敷出——《新轨道读本 3》3.5 的判据。推导：

    * 用冰数 = 减速波数 + w9 + w19 + （w20 用不用）
    * 平衡要求 总时长 ≥ 用冰数 × 每冰所需时间
    * 总时长 = 固定部分 + 加速波×6秒 + 减速波×平均波长

    反解平均波长即得。``fast_waves`` 是 w1~w8 与 w10~w18 内的加速波总数。
    """
    cfg = config or SeasonConfig()
    slow = DYNAMIC_WAVES - fast_waves
    if slow <= 0:
        raise ValueError("加速波数不能超过动态部分的 %d 波" % DYNAMIC_WAVES)
    per_ice = cfg.ice_cd_cs / max(1, cfg.ice_slots)
    fixed = cfg.opening_cs + sum(cfg.fixed_lengths.get(n, 0) for n in (9, 19, 20))
    ice = slow + 2 + ice_on_final
    return (ice * per_ice - fixed - fast_waves * FAST_WAVE_CS) / slow


def _ice_produced_by(t_cs: int, cfg: SeasonConfig) -> int:
    """到 ``t_cs`` 为止一共攒出多少冰。

    同时存冰：每 ``cd`` 出一批 ``slots`` 个。
    交替存冰：每 ``cd / slots`` 出一个（长期速率相同，颗粒更细）。
    """
    if cfg.ice_slots <= 0 or t_cs <= 0:
        return 0
    if cfg.stagger:
        step = cfg.ice_cd_cs / cfg.ice_slots
        return int(t_cs // step)
    return cfg.ice_slots * (t_cs // cfg.ice_cd_cs)


def _wave_ice_uses(track: Track, idx: int) -> int:
    """循环第 ``idx`` 波用了几次冰（上下半场都算）。"""
    wave = track.waves[idx]
    n = 0
    for half in (wave.top, wave.bottom):
        if half is None:
            continue
        n += sum(op.count for op in half.ops if op.kind == KIND_ICE)
    if wave.bottom is None and wave.mirrored:
        n *= 2  # 简写：对称的另一半场也要用一次
    return n


def expand_season(
    track: Track,
    config: Optional[SeasonConfig] = None,
    *,
    lengths: Optional[Sequence[Optional[int]]] = None,
) -> SeasonPlan:
    """把 ``track`` 的循环重复铺满 20 波，并结出冰账。

    ``lengths`` 可以整关逐波覆盖（长度必须是 20），用于手写波长表；否则波长
    取自轨道每一波的 ``length_cs``，缺的那一波记一条 ``MISSING_LENGTH``。

    冰的记账粒度是**波**：把一波要用的冰记在该波起点。冰卡 CD 是 5000cs、
    一波最短 601cs，所以按波结账不会把跨波的产出算错方向。
    """
    cfg = config or SeasonConfig()
    if not track.waves:
        raise ValueError("track has no waves")
    if lengths is not None and len(lengths) != WAVES_PER_LEVEL:
        raise ValueError("lengths must have %d entries" % WAVES_PER_LEVEL)

    issues: List[Diagnostic] = []
    ncyc = len(track.waves)
    entry = (cfg.entry - 1) % ncyc

    waves: List[SeasonWave] = []
    t = cfg.opening_cs
    bank = cfg.ice_initial
    produced_so_far = 0
    used_total = 0
    deficits: List[int] = []

    for no in range(1, WAVES_PER_LEVEL + 1):
        # 先把这一波开始前攒出来的冰入账
        grown = _ice_produced_by(t, cfg) - produced_so_far
        if grown:
            bank += grown
            produced_so_far += grown

        idx: Optional[int] = (entry + no - 1) % ncyc
        if lengths is not None:
            length = lengths[no - 1]
        elif no in cfg.fixed_lengths:
            length = cfg.fixed_lengths[no]      # 只覆盖波长，操作仍来自循环
        else:
            length = track.waves[idx].length_cs
        if no in cfg.skip_ops:
            idx = None

        used = _wave_ice_uses(track, idx) if idx is not None else 0
        if used:
            bank -= used
            used_total += used
            if bank < 0:
                deficits.append(no)
                issues.append(Diagnostic(
                    "error", "ICE_DEFICIT",
                    "wave %d needs %d ice but the bank is %d short" % (no, used, -bank),
                    no, None))

        waves.append(SeasonWave(
            no=no, length_cs=length, start_cs=t, cycle_index=idx,
            ice_used=used, ice_left=bank,
            is_flag=(no % WAVES_PER_FLAG == 0)))

        if length is None:
            issues.append(Diagnostic(
                "warning", "MISSING_LENGTH",
                "wave %d has no length; total time is a lower bound" % no, no, None))
        else:
            t += length

    return SeasonPlan(
        waves=tuple(waves), total_cs=t,
        ice_produced=_ice_produced_by(t, cfg),
        ice_produced_usable=produced_so_far, ice_used=used_total,
        ice_initial=cfg.ice_initial, deficits=tuple(deficits),
        issues=tuple(issues))
