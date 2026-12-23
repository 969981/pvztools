"""阵容（``data/lineups.json`` 的一条）-> 展开所需的场地信息。

`expand()` 需要知道炮位、存冰位和能放垫材的行；这些本来就写在阵容里，但
之前没有地方把它们读出来，调用方只好各自手搓——手搓的结果是只传了
``cob_positions``，于是展开时刷出上千条 ``ICE_SHORTAGE`` / ``FODDER_NO_ROW``，
看着像解有问题，其实是上下文没给全。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Tuple

from ..enums import Scene
from .expand import ExpandContext

__all__ = ["COB_NAME", "ICE_NAMES", "cob_positions", "ice_slots",
           "fodder_rows", "context_for_lineup"]

#: `lineups.json` 里加农炮的名字
COB_NAME = "Cobcannon"
#: 能当「冰」用的植物：寒冰菇本体，以及可以铲了改种冰的模仿者位
ICE_NAMES = ("Iceshroom",)
#: 只是「地面/水面」的承载物，不算占位——它们上面还能再种东西
_CONTAINERS = frozenset({"Lilypad", "Pot", "Flowerpot"})
#: 套在别的植物外面的壳，同理不算独占一格
_SHELLS = frozenset({"Pumpkin", "Ladder"})


def _cells(lineup: Mapping[str, Any]) -> Sequence[Mapping[str, Any]]:
    cells = lineup.get("cells")
    if cells is None:
        raise ValueError("lineup 缺少 'cells'；要用 data.load_lineups() 的条目")
    return cells


def cob_positions(lineup: Mapping[str, Any]) -> Tuple[Tuple[int, int], ...]:
    """炮位 ``(row, col)``，col 是加农炮**左半格**的列（游戏里炮占两列）。"""
    return tuple((c["row"], c["col"]) for c in _cells(lineup) if c["name"] == COB_NAME)


def ice_slots(lineup: Mapping[str, Any]) -> Tuple[Tuple[int, int], ...]:
    """存冰位 ``(row, col)``。"""
    return tuple((c["row"], c["col"]) for c in _cells(lineup) if c["name"] in ICE_NAMES)


def _occupied(lineup: Mapping[str, Any]) -> set:
    """真正被占住的格子——容器（莲叶/花盆）与外壳（南瓜/梯子）不算。

    莲叶上面还要种东西、南瓜是套在植物外面的，把它们算成占位会让几乎每一格
    都「有人」，垫材行就全空了。
    """
    return {(c["row"], c["col"]) for c in _cells(lineup)
            if c["name"] not in _CONTAINERS and c["name"] not in _SHELLS}


def fodder_rows(lineup: Mapping[str, Any],
                cols: Iterable[int] = (8, 9)) -> Tuple[int, ...]:
    """能放垫材的行：后场 ``cols`` 里还有空格的行。

    垫材是临时种下、垫一下就铲的，所以要的是「空得下」而不是「已经有」。
    """
    occ = _occupied(lineup)
    rows = sorted({c["row"] for c in _cells(lineup)})
    cols = tuple(cols)
    return tuple(r for r in rows if any((r, col) not in occ for col in cols))


def context_for_lineup(lineup: Mapping[str, Any],
                       scene: Optional[str] = None,
                       **overrides: Any) -> ExpandContext:
    """从一条阵容直接造出 :class:`ExpandContext`。

    ``scene`` 默认取阵容自己的场地；``overrides`` 原样透传给 ExpandContext，
    方便调用方只改其中一项（例如指定 ``default_cob_col``）。
    """
    sc = scene or lineup.get("scene")
    if not sc:
        raise ValueError("lineup 没有 scene，且调用时也没指定")
    Scene.from_code(sc)                   # 场地码不对就当场报错，别拖到展开时
    kwargs: Dict[str, Any] = {
        "scene": sc,
        "cob_positions": cob_positions(lineup),
        "ice_slots": ice_slots(lineup),
        "fodder_rows": fodder_rows(lineup),
    }
    kwargs.update(overrides)
    return ExpandContext(**kwargs)
