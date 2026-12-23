"""按阵容挑「解」——把 ``solutions.json`` 接到执行路径上。

数据本身在 :func:`pvztools.data.load_solutions`，但那是一整袋 965 条；要跑一局
需要的是「这个阵、这种出怪，有哪些解可以用」。之前这一步没人做，
``control.play`` 只好硬编码一条 ``DEFAULT_TRACK``。

挑选是**保守**的：默认只给解析得通、且每波都有波长的解——没有波长就展开不成
带时刻的计划，拿去执行等于瞎打。要看全部（含残缺的）传 ``runnable_only=False``。
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Union

from . import load_lineups, load_solutions

__all__ = ["solutions_for", "lineup_index_of", "best_solution",
           "per_wave_groups", "build_track"]


def _parse(raw: str):
    from ..schema.track.shorthand import parse_shorthand  # 延迟导入：data 不该在导入期依赖 schema
    return parse_shorthand(raw)


def lineup_index_of(lineup: Union[int, str, Mapping[str, Any]],
                    scene: Optional[str] = None) -> Optional[int]:
    """把「下标 / 名字 / 阵容条目」统一成 ``lineups.json`` 的下标。

    名字在不同场地可能重名（``二十炮(极限)`` 就有 DE 和 ME 两条），所以重名时
    必须给 ``scene``，否则返回 ``None`` 而不是随便挑一个。
    """
    if isinstance(lineup, int):
        return lineup
    if isinstance(lineup, Mapping):
        if lineup.get("index") is not None:
            return int(lineup["index"])
        lineup, scene = lineup.get("name"), scene or lineup.get("scene")
    if not lineup:
        return None
    hits = [x for x in load_lineups() if x["name"] == lineup]
    if scene:
        hits = [x for x in hits if x["scene"] == scene]
    return hits[0]["index"] if len(hits) == 1 else None


def per_wave_groups(rows: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """把逐波式条目按「同一页 + 同一出怪」聚成**一条**解。

    wiki / 贴吧的阵解常写成 ``w1: ... w2: ...``，抓取时每一波是独立一行。但那
    13 行本来就是一个解——按单波看，每条都只有一波、没有循环，会被
    ``runnable_only`` 全部滤掉（DE 二十炮就是这么整个消失的）。

    ``parts`` 保留每一波的原文，``waves`` 记下原始波号（不一定连续：原帖可能
    只给了 w1~w13，下半场写「后同 w4~9」）。**不能**把各波用 ``|`` 拼成一串
    再解析——每条自带 ``,1149`` 波长与 ``(241414)`` 落点，拼起来这些会互相串味；
    要逐条解析再合并（见 :func:`build_track`）。
    """
    groups: Dict[Any, List[Mapping[str, Any]]] = {}
    for r in rows:
        if r.get("wave") is None:
            continue
        groups.setdefault((r.get("lineup_index"), r.get("page"), r.get("spawn")), []).append(r)
    out = []
    for (idx, page, spawn), items in groups.items():
        items = sorted(items, key=lambda r: r["wave"])
        first = items[0]
        out.append({
            **{k: first.get(k) for k in ("scene", "source", "page", "url",
                                         "citation", "lineup_name", "lineup_match")},
            "lineup_index": idx, "spawn": spawn,
            "raw": " | ".join(r["raw"] for r in items),
            "parts": [r["raw"] for r in items],
            "waves": [r["wave"] for r in items],
            "wave": None,
            "parses": all(r.get("parses") for r in items),
            "per_wave": True,
        })
    return out


def build_track(sol: Mapping[str, Any], **kw: Any):
    """把一条解变成 :class:`~pvztools.schema.track.ast.Track`。

    逐波式的解由 ``parts`` 逐条解析后合并——这样每一波各自的波长与落点都留得住。
    ``kw`` 透传给 ``parse_shorthand``（``local_symbols`` / ``keep_unknown``）。
    """
    from dataclasses import replace
    if not sol.get("per_wave"):
        return _parse_kw(sol["raw"], **kw)
    waves = []
    meta_notes: List[str] = []
    for i, part in enumerate(sol["parts"]):
        t = _parse_kw(part, **kw)
        for w in t.waves:
            waves.append(replace(w, selector=(len(waves),)))
        meta_notes.extend(t.meta.get("normalized_from", []))
    first = _parse_kw(sol["parts"][0], **kw)
    meta = dict(first.meta)
    meta.update({"raw": sol["raw"], "normalized_from": sorted(set(meta_notes)),
                 "per_wave": sol["waves"]})
    return replace(first, waves=tuple(waves), meta=meta)


def _parse_kw(raw: str, **kw: Any):
    from ..schema.track.shorthand import parse_shorthand
    return parse_shorthand(raw, **kw)


def _runnable(sol: Mapping[str, Any]) -> bool:
    """能不能拿去展开成计划。

    要求刻意放宽到「至少两波、至少一波有波长」：逐波式的原帖常写
    ``w6: 同 w4`` 而不重复给波长，早先「每波都要有波长」的筛法会把整条
    DE 二十炮滤掉——而那恰恰是全库**唯一**带真落点的解。缺的波长由
    ``expand()`` 以 ``LEN_MISSING`` 报出来，不在这里一票否决。

    未知符号用 ``keep_unknown`` 兜住（``H``/``s`` 这类局部符号没声明时
    不该让整条解不可用）。
    """
    try:
        t = build_track(sol, keep_unknown=True)
    except Exception:                                            # noqa: BLE001
        return False
    return len(t.waves) >= 2 and any(w.length_cs for w in t.waves)


def solutions_for(lineup: Union[int, str, Mapping[str, Any]],
                  scene: Optional[str] = None,
                  spawn: Optional[str] = None,
                  runnable_only: bool = True) -> List[Dict[str, Any]]:
    """这个阵可用的解，长的（波数多）排前面。

    ``spawn``（慢速关 / 变速关 / 快速关 / 极速关…）用来过滤：同一个阵在不同出怪
    下要用不同的解。**只筛掉明确标了别的出怪的**——没标出怪的解一律保留，因为
    965 条里只有 33 条带标注，按「没标就是不适用」筛会把能用的解全丢掉。
    """
    idx = lineup_index_of(lineup, scene)
    if idx is None:
        return []
    rows = load_solutions()
    out = [s for s in rows if s.get("lineup_index") == idx and s.get("wave") is None]
    out += [g for g in per_wave_groups(rows) if g["lineup_index"] == idx]
    if spawn:
        out = [s for s in out if s.get("spawn") in (None, spawn)]
    if runnable_only:
        out = [s for s in out if _runnable(s)]

    def rank(s: Mapping[str, Any]):
        try:
            t = build_track(s, keep_unknown=True)
        except Exception:                                        # noqa: BLE001
            return (True, True, True, 0)
        # 带落点的排最前——那是原文给的，不是我们按约定填的；
        # 其次是波长齐全的（能整条排出时刻），再次是标了出怪的。
        has_target = any(o.target for w in t.waves
                         for h in (w.top, w.bottom) if h for o in h.ops)
        full_len = all(w.length_cs for w in t.waves)
        return (not has_target, not full_len, s.get("spawn") is None, -len(t.waves))

    return sorted(out, key=rank)


def best_solution(lineup: Union[int, str, Mapping[str, Any]],
                  scene: Optional[str] = None,
                  spawn: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """`solutions_for` 的第一条；没有就 ``None``（**不编**）。"""
    hits = solutions_for(lineup, scene, spawn)
    return hits[0] if hits else None
