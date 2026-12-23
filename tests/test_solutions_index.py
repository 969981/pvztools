"""Tests for pvztools.data.solutions_index（按阵容挑解）。"""
import pytest

from pvztools.data import best_solution, load_lineups, load_solutions, solutions_for
from pvztools.data.solutions_index import build_track, lineup_index_of, per_wave_groups


def test_lineup_lookup_by_index_name_and_entry():
    L = load_lineups()
    x = [y for y in L if y["name"] == "经典八炮" and y["scene"] == "PE"][0]
    assert lineup_index_of(x["index"]) == x["index"]
    assert lineup_index_of("经典八炮", "PE") == x["index"]
    assert lineup_index_of(x) == x["index"]


def test_ambiguous_name_without_scene_is_refused():
    """``二十炮(极限)`` 在 DE 和 ME 各有一条——不给场地就不能随便挑一个。"""
    assert lineup_index_of("二十炮(极限)") is None
    assert lineup_index_of("二十炮(极限)", "DE") is not None
    assert lineup_index_of("二十炮(极限)", "ME") is not None


def test_per_wave_entries_group_into_one_solution():
    """``w1: … w13: …`` 本来就是一个解，不是 13 个。

    抓取时每一波是独立一行；按单波看每条都只有一波，会被 runnable 全滤掉——
    DE 二十炮就是这么整个消失过一次。
    """
    groups = per_wave_groups(load_solutions())
    assert groups
    de = [g for g in groups if "de_二十炮" in (g["page"] or "")]
    assert len(de) == 1
    assert de[0]["waves"] == list(range(1, 14))
    assert len(de[0]["parts"]) == 13
    assert de[0]["per_wave"] is True


def test_per_wave_track_keeps_each_wave_length_and_target():
    """逐波解必须逐条解析再合并——用 ``|`` 拼成一串会让各波的波长/落点串味。"""
    sol = [g for g in per_wave_groups(load_solutions())
           if "de_二十炮" in (g["page"] or "")][0]
    t = build_track(sol, keep_unknown=True)
    assert len(t.waves) == 13
    assert t.waves[0].length_cs == 1149          # w1 的波长没跑到别的波上
    targets = [o.target.rows for w in t.waves for h in (w.top, w.bottom) if h
               for o in h.ops if o.target]
    assert targets, "这是全库唯一带原文落点的解"
    assert (2, 4) in targets


def test_de_twenty_cob_is_selectable():
    """放宽 runnable 之后，DE 二十炮必须选得出来。

    早先要求「每波都有波长」，但逐波原帖常写 ``w6: 同 w4`` 不重复给——
    那条筛法把唯一带落点的解也筛掉了。缺的波长交给 expand() 报 LEN_MISSING。
    """
    got = solutions_for("二十炮(极限)", "DE")
    assert got, "DE 二十炮应当有可用解"
    assert got[0]["per_wave"] is True


def test_ranking_prefers_real_landing_spots(monkeypatch):
    """带原文落点的排最前——那是来源给的，不是我们按约定填的。"""
    got = solutions_for("二十炮(极限)", "DE")
    t = build_track(got[0], keep_unknown=True)
    assert any(o.target for w in t.waves for h in (w.top, w.bottom) if h
               for o in h.ops)


def test_spawn_filter_keeps_untagged_solutions():
    """按出怪过滤时，**没标出怪的解要保留**。

    965 条里只有几十条带标注；按「没标就是不适用」筛会把能用的解全丢掉。
    """
    all_ = solutions_for("经典八炮", "PE")
    slow = solutions_for("经典八炮", "PE", spawn="慢速关")
    assert all_ and len(slow) == len([s for s in all_
                                      if s.get("spawn") in (None, "慢速关")])


def test_best_solution_returns_none_instead_of_inventing():
    assert best_solution("这个阵不存在", "PE") is None


def test_coverage_is_reported_honestly():
    """有可用解的阵只是少数——这个数字必须能被读出来，不能靠感觉。"""
    L = load_lineups()
    have = [x for x in L if solutions_for(x["index"])]
    assert 20 <= len(have) < len(L)
