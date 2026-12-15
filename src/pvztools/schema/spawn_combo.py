"""出怪组合的分类——判断一关是快是慢，进而判断哪些操作能用。

来源：《新轨道读本 3. 熟能生巧》第 4 章（Crescebdo / 渐强）。
见 ``docs/research/xinguidao.md``。

**为什么要分类。** 出怪组合对刷新节奏影响极大：有些关红白同出、外加厚血肉盾
若干，等半天不刷新；有些一掰就碎，节奏原地起飞。而**热过渡通常只用在慢速关**
——用在变速关或快速关容易*意外刷新*导致翻车。所以排节奏前先看这一关是什么关。

**血量贡献** = 权重 × 血量，直观理解成「该僵尸在总血量里的存在感」。再配合
「进入植物攻击范围的速度」，就把僵尸分成两极：

* **四大乌龟**（血量贡献高 + 慢）：红眼、白眼、铁桶、铁门 —— 显著拖满节奏
* **五大脆皮**（血量贡献低 + 快）：舞王、跳跳、小丑、海豚、扶梯 —— 显著加快节奏

其余（橄榄球那样「高贡献但快」，或「低贡献但慢」）都是中间派。

> 我们用 ``docs/research/enum-tables.md`` 的权重（``gZombieDefs.mPickWeight``）
> 与血量独立复算过血量贡献：套上无尽的权重调整后，前四名正是红、门、白、桶，
> 与原文的四大乌龟逐个对上。橄榄球排第五但因为「快」被归中间派。速度那一维
> 原文只给了图，没给数值，所以这两组名单按原文钉死（见 ``TANKS`` / ``RUSHERS``）。

**出怪组合的生成规则。** 原文 4.1 给了四条，但用年度版反编译核对后**三条需要
修正**——原文是新手向的近似说法，下面括号里是源码结论：

* ~~僵尸种类固定 9~11 种~~ → 实为 **3~11 种**：普僵(1) + 路障或读报(1) +
  ``min(mSurvivalStage + 1, 9)`` 个随机种类。从 stage ≥ 8（无尽第 9 关）起才恒
  为 11 种，原文说的正是那之后的「后期」。**stage 0 走另一条硬编码分支，只有
  3 种**：普僵、路障、铁桶。（@0x429210 / @0x4293C0
  @0x004293c0）
* **必定包含普僵** —— 成立。
* 必定包含路障/读报之一 —— 成立，但概率要限定：**仅 stage ≥ 1** 时
  ``MTRand::Next(5) == 0`` 出读报，否则出路障（1/5 vs 4/5）；**stage 0 恒为路障，
  永远不出读报**。
* ~~每波 50 只~~ → 50 是每波的**槽位上限**，不是固定条数。实际条数由「点数预算」
  决定，只有预算够大才顶到 50（``Board::PickZombieWaves`` @0x0040c7d0 的
  ``while (points > 0 && slot < 0x32)``）。预算分两支：
  ``stage ≥ 1`` 用 ``((20*stage + waveIndex) * 2) / 5 + 1``，
  ``stage == 0`` 用 ``waveIndex / 3 + 1``；旗帜波另外先塞
  ``min(points, 8)`` 只普僵 + 1 只旗帜僵，然后 ``points = ftol(points * 2.5)``。

**红眼的特殊生成机制**（原文：「累积 ≥ 50 只后非旗帜波不再刷红眼」，称作
「变速」）——方向对，但三处细节要改，见 :data:`GIGA_SHIFT_THRESHOLD` 与
:func:`giga_cap_for`。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import FrozenSet, Iterable, List, Tuple

from .enums import ZombieType

__all__ = [
    "TANKS",
    "RUSHERS",
    "SLOW", "FAST", "SHIFTING", "BLAZING",
    "GIGA_SHIFT_THRESHOLD",
    "GIGA_RAMP_START", "GIGA_RAMP_END", "GIGA_PICK_WEIGHT",
    "giga_cap_for",
    "ComboInfo",
    "classify_combo",
    "hot_transition_safe",
]

#: 四大「乌龟」：血量贡献高且慢，显著拖满节奏。
TANKS: FrozenSet[ZombieType] = frozenset({
    ZombieType.GIGA_GARGANTUAR,   # 红眼
    ZombieType.GARGANTUAR,        # 白眼
    ZombieType.BUCKETHEAD,        # 铁桶
    ZombieType.SCREEN_DOOR,       # 铁门
})

#: 五大「脆皮」：血量贡献低且快，显著加快节奏。
RUSHERS: FrozenSet[ZombieType] = frozenset({
    ZombieType.DANCING,           # 舞王
    ZombieType.POGO,              # 跳跳
    ZombieType.JACK_IN_THE_BOX,   # 小丑
    ZombieType.DOLPHIN_RIDER,     # 海豚
    ZombieType.LADDER,            # 扶梯
})

#: 红眼在非旗帜波被排除的计数上限。**50 是天花板，不是恒定阈值**——真实阈值是
#: 一条线性斜坡（见 :func:`giga_cap_for`），要 ``flagsCompleted >= 109`` 才取到 50。
GIGA_SHIFT_THRESHOLD = 50
#: 斜坡的两端（``TodAnimateCurve(timeStart=10, timeEnd=110, from=1, to=50, LINEAR)``，
#: ``Board::PickZombieType`` @0x410DE0，判定段 0x00410f34..0x00410f75）。
GIGA_RAMP_START, GIGA_RAMP_END = 10, 110
#: 未达上限时红眼以这个权重参与抽取——**不是表值 6000**。
GIGA_PICK_WEIGHT = 1000

SLOW = "slow"          # 慢速关：红白同出
FAST = "fast"          # 快速关：无巨人
SHIFTING = "shifting"  # 变速关：有红无白
BLAZING = "blazing"    # 极速关：快速关中的快速关


@dataclass(frozen=True)
class ComboInfo:
    """一个出怪组合的分类结果。"""

    kind: str                       # SLOW / FAST / SHIFTING / BLAZING
    tanks: Tuple[ZombieType, ...]   # 组合里的乌龟
    rushers: Tuple[ZombieType, ...]  # 组合里的脆皮
    reason: str

    @property
    def refresh_is_slow(self) -> bool:
        return self.kind == SLOW

    @property
    def refresh_is_unstable(self) -> bool:
        """变速关的刷新节奏「非常不稳定」——变速前像慢速关，变速后像快速关。"""
        return self.kind == SHIFTING


def giga_cap_for(flags_completed: int, flag_wave: bool = False) -> int:
    """这一波表里最多允许出现多少只红眼，超过就不再抽红眼。

    原文说「累积 50 只」，源码里其实是一条线性斜坡：

    * 非旗帜波：``TodAnimateCurve(10, 110, age=flags_completed, 1 -> 50, LINEAR)``
    * 旗帜波：另一条曲线 ``(14, 100, 1 -> 50)``，且比的是**本波**计数（每波清零），
      所以**不受累计封顶影响**

    ``flags_completed`` = ``Board::GetSurvivalFlagsCompleted`` (0x00416760)，
    无尽下 = ``mCurrentWave / 10 + mSurvivalStage * 2``。

    ⚠️ 比较对象是 ZombiePicker +0x110 的「**整张波表累计**」计数，每次
    ``PickZombieWaves`` 会重置（@0x40C650）——**不是整局无尽累加**。
    这是原文最容易让人误解的一点。

    >>> giga_cap_for(0)
    1
    >>> giga_cap_for(110)
    50
    """
    lo, hi = (14, 100) if flag_wave else (GIGA_RAMP_START, GIGA_RAMP_END)
    if flags_completed <= lo:
        return 1
    if flags_completed >= hi:
        return GIGA_SHIFT_THRESHOLD
    span = (flags_completed - lo) / (hi - lo)
    return int(round(1 + span * (GIGA_SHIFT_THRESHOLD - 1)))


def classify_combo(zombies: Iterable[ZombieType]) -> ComboInfo:
    """把一个出怪组合归入慢速 / 快速 / 变速 / 极速关。

    ``zombies`` 是这一关允许出现的僵尸种类（如 ``game.spawn_allowed``）。

    >>> classify_combo([ZombieType.GIGA_GARGANTUAR, ZombieType.GARGANTUAR]).kind
    'slow'
    >>> classify_combo([ZombieType.GIGA_GARGANTUAR]).kind
    'shifting'
    """
    present = {ZombieType(z) for z in zombies}
    tanks = tuple(sorted(present & TANKS))
    rushers = tuple(sorted(present & RUSHERS))
    giga = ZombieType.GIGA_GARGANTUAR in present
    white = ZombieType.GARGANTUAR in present

    if giga and white:
        return ComboInfo(SLOW, tanks, rushers, "红白同出，乌龟多脆皮少，刷新慢")
    if giga:
        return ComboInfo(SHIFTING, tanks, rushers,
                         "有红无白：红眼累计到上限后非旗帜波不再刷红"
                         f"（上限随进度爬升，最高 {GIGA_SHIFT_THRESHOLD}，"
                         "见 giga_cap_for），变速前像慢速关、变速后像快速关")
    if white:
        return ComboInfo(SLOW, tanks, rushers, "有白眼，节奏偏慢")
    # 无巨人 = 快速关；几乎全员脆皮则是极速关
    if len(rushers) >= len(RUSHERS) - 1 and not tanks:
        return ComboInfo(BLAZING, tanks, rushers, "无巨人且几乎全员脆皮，刷新疾如闪电")
    return ComboInfo(FAST, tanks, rushers, "无巨人，刷新较快")


def hot_transition_safe(zombies: Iterable[ZombieType]) -> Tuple[bool, str]:
    """这一关用**热过渡**安不安全。

    热过渡 = 在冰变奏的减速波里用炮（或灰烬）炸掉冰车、矿工——它们不受冰控，
    是「分离操作」最常见的一种。但冰车的血量贡献并不低，多炸一炮就多一份刷新
    压力，所以原文的忠告是：**热过渡通常只用在慢速关**，用在变速关或快速关
    容易意外刷新导致翻车，切记。
    """
    info = classify_combo(zombies)
    if info.kind == SLOW:
        return True, "慢速关，热过渡安全"
    return False, f"{info.reason}；热过渡有意外刷新的风险"
