"""僵尸威胁时刻表——自己推波长时用的原始依据。

来源：《新轨道读本 5. 游刃有余》1.2~1.3（Crescebdo / 渐强，bilibili cv18135659）。
见 ``docs/research/xinguidao.md``。

两个概念（原文定义）：

* **硬波长**：给定某种压制需求，*能确保某种僵尸不存在任何威胁* 的波长。
* **软波长**：*将某种僵尸的威胁控制在一定范围* 的波长（概率性的）。

用哪种取决于后果：**致命伤害用硬波长**（跳跳偷家、撑杆/海豚破阵、巨人锤击），
**非致命伤害用软波长**（扶梯蹭炮、投篮投掷、矿工/小鬼蹭底线炮）。

**表里存的是「时机」不是波长。** 原文：「为保护读者的眼睛，实际列出的是时机，
而非波长，波长需额外 +200 或补足至 601」——见 :func:`length_for`。

推波长的用法：把这一波相关的威胁都列出来，取**最小**的硬波长，就杜绝了一切
威胁；差一点转不动时再退而求其次用软波长。原文的 FE 最简四炮例子：某个加速波
想用 N，相关硬波长是「不让投篮出手 7.46s」与「保证小丑不炸核 7.5s」，取小得
7.46s。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

__all__ = ["Threat", "THREATS", "length_for", "hard_floor", "threats_for", "zombie_names"]

#: 时机 -> 波长：还要留出刷新判定到实际刷出的 200cs，且不低于波长下限。
REFRESH_TAIL_CS = 200
WAVE_FLOOR_CS = 601


def length_for(moment_cs: int) -> int:
    """把「时机」换成可用的**波长**。"""
    return max(WAVE_FLOOR_CS, moment_cs + REFRESH_TAIL_CS)


@dataclass(frozen=True)
class Threat:
    """一条威胁记录。``moment_cs`` 是威胁成立的最早时刻（不是波长）。"""

    zombie: str
    what: str            # 威胁的具体形式
    moment_cs: int
    lane: str            # "land" | "water"
    wave: str            # "fast"（加速波）| "slow"（减速波，完美预判冰）
    hard: bool           # True = 硬波长（原文加粗），False = 软波长
    zone: str = ""       # 前场 / 中场 / 后场

    @property
    def length_cs(self) -> int:
        return length_for(self.moment_cs)


def _t(*args, **kw) -> Threat:
    return Threat(*args, **kw)


#: 《新轨道读本 5》1.3「常用的硬/软波长」。粗体（hard=True）为硬波长。
THREATS: Tuple[Threat, ...] = (
    # --- 陆路 · 加速波 ---
    # 342：实机量过（2026-12，泳池无尽 100 面旗以上）：普通波 918 只伴舞最早 341–396 出现，
    # 旗帜波 54 只最早 342。
    _t("舞王", "召唤伴舞", 342, "land", "fast", True, "前场"),
    _t("舞王", "召唤伴舞（有八列炮时）", 319, "land", "fast", True, "前场"),
    _t("扶梯", "啃八列炮", 380, "land", "fast", False, "前场"),
    _t("小丑", "爆炸", 550, "land", "fast", True, "前场"),
    _t("冰车", "碾压八列炮", 699, "land", "fast", True, "前场"),
    _t("撑杆", "对八列炮跳跃完毕", 789, "land", "fast", True, "前场"),
    _t("撑杆", "啃六列炮", 899, "land", "fast", False, "前场"),
    _t("巨人", "对八列炮举锤", 894, "land", "fast", True, "前场"),
    _t("冰车", "碾压七列炮", 1110, "land", "fast", True, "中场"),
    _t("冰车", "碾压六列炮", 1628, "land", "fast", True, "中场"),
    _t("投篮", "投掷", 547, "land", "fast", False, "后场"),
    # --- 水路 · 加速波 ---
    _t("潜水", "啃九列", 300, "water", "fast", False),
    _t("海豚", "对八列跳跃完毕", 649, "water", "fast", True),
    _t("海豚", "对七列炮跳跃完毕", 716, "water", "fast", True),
    # --- 陆路 · 减速波（完美预判冰）---
    _t("小丑", "爆炸", 950, "land", "slow", True, "前场"),
    _t("小丑", "以万分之 5 的炸率炸八列炮", 1097, "land", "slow", False, "前场"),
    _t("扶梯", "啃八列炮", 1151, "land", "slow", False, "前场"),
    _t("小丑", "被垫材阻挡后以万分之 5 炸率炸八列炮", 1303, "land", "slow", False, "前场"),
    _t("小丑", "晚爆丑爆炸", 1832, "land", "slow", False, "前场"),
    _t("扶梯", "啃七列炮", 1520, "land", "slow", False, "中场"),
    _t("投篮", "投掷", 1730, "land", "slow", False, "后场"),
    _t("矿工", "啃底线", 1616, "land", "slow", True, "后场"),
    # --- 水路 · 减速波（完美预判冰）---
    _t("潜水", "啃九列", 936, "water", "slow", False),
    _t("海豚", "对八列跳跃完毕", 1185, "water", "slow", True),
    _t("海豚", "对七列炮跳跃完毕", 1352, "water", "slow", True),
)


def threats_for(wave: str, lane: Optional[str] = None,
                hard_only: bool = False) -> List[Threat]:
    """筛出某类波、某条路上的威胁，按时刻从早到晚。"""
    if wave not in ("fast", "slow"):
        raise ValueError("wave 只能是 'fast'（加速波）或 'slow'（减速波）")
    out = [x for x in THREATS if x.wave == wave
           and (lane is None or x.lane == lane)
           and (x.hard or not hard_only)]
    return sorted(out, key=lambda x: x.moment_cs)


def hard_floor(wave: str, lane: Optional[str] = None,
               exclude: Iterable[str] = (),
               only: Optional[Iterable[str]] = None) -> Tuple[int, Threat]:
    """这一波能杜绝一切（硬）威胁的**最大**波长，以及卡住它的那条威胁。

    原文的做法：把相关的硬波长都列出来取最小值。

    ``only`` 给出场上**实际存在**的僵尸，``exclude`` 反过来剔除若干种。多数
    时候该用 ``only``：这张表覆盖了所有僵尸，而一关只出几种，不加限定算出来
    的下限会被一个根本不在场的僵尸（往往是舞王）卡死——原文的说法是其它僵尸
    「纯属打酱油」。
    """
    cands = threats_for(wave, lane, hard_only=True)
    if only is not None:
        keep = set(only)
        cands = [x for x in cands if x.zombie in keep]
    cands = [x for x in cands if x.zombie not in set(exclude)]
    if not cands:
        raise ValueError("没有可用的硬波长记录（only/exclude 把它们都滤掉了？）")
    worst = min(cands, key=lambda x: x.moment_cs)
    return worst.length_cs, worst


def zombie_names(hard_only: bool = False) -> List[str]:
    """表里出现过的全部僵尸名，供 ``only=`` 取用。"""
    return sorted({x.zombie for x in THREATS if x.hard or not hard_only})
