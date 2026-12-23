"""Tests for the bundled 解 (track) corpus, ``pvztools/data/solutions.json``."""
import re

import pytest

from pvztools.data import (
    load_lineups,
    load_solutions,
    load_solutions_raw,
    solutions_path,
)
from pvztools.schema.track.shorthand import parse_shorthand

SCENES = {"PE", "DE", "NE", "FE", "RE", "ME", ""}


@pytest.fixture(scope="module")
def sols():
    return load_solutions()


def test_bundled_file_is_present_and_documented():
    assert solutions_path().is_file()
    doc = load_solutions_raw()
    # 署名不能被剥掉：wiki 是 CC BY-SA，贴吧是吧务口头允许收录
    assert "CC BY-SA" in doc["license_note"]
    assert doc["source"] and doc["format"]


def test_every_entry_carries_its_source(sols):
    """两个来源都要求保留出处：要么有 url，要么有 citation。"""
    assert sols
    for r in sols:
        assert r["source"] in ("wiki", "tieba"), r
        assert re.match(r"https?://", r["url"] or "") or r["citation"], r


def test_index_is_dense_and_scene_is_known(sols):
    """scene 只收 6 个场地码。

    上游语料那一列混进过 ``-`` / ``?`` / ``day`` / ``无炮``；``day`` 分不出
    DE 还是 RE，``night`` 分不出 NE/FE/ME，所以一律归空而不是瞎猜。
    """
    assert [r["index"] for r in sols] == list(range(len(sols)))
    assert {r["scene"] for r in sols} <= SCENES


def test_lineup_backrefs_resolve(sols):
    """``lineup_index`` 必须真的指向 lineups.json 里同名的那一条。"""
    lineups = load_lineups()
    linked = [r for r in sols if r["lineup_index"] is not None]
    assert linked, "至少应有一部分解对上了阵容目录"
    for r in linked:
        L = lineups[r["lineup_index"]]
        assert L["name"] == r["lineup_name"], r
        assert r["lineup_match"] in ("exact", "loose")
    # 没对上的必须三个字段一起为空，不能半挂
    for r in sols:
        if r["lineup_index"] is None:
            assert r["lineup_name"] is None and r["lineup_match"] is None, r


def test_loose_match_never_cuts_a_compound_name(sols):
    """宽松匹配必须落在词边界上。

    否则「PE. 纯爷们十六炮」会被认成目录里的「十六炮」、「空炸十四炮」被认成
    「十四炮」——那是**不同的阵**，比不匹配更糟。
    """
    for r in sols:
        if r["lineup_match"] != "loose":
            continue
        text = r.get("lineup_label") or r["page"] or ""
        name = r["lineup_name"]
        assert any(
            not re.match(r"[一-鿿]", text[m.start() - 1] if m.start() else "")
            and not re.match(r"[一-鿿]", text[m.end()] if m.end() < len(text) else "")
            for m in re.finditer(re.escape(name), text)
        ), (name, text)


def test_parses_flags_agree_with_the_parser(sols):
    """``parses`` / ``parses_lenient`` 是抓取时记下的快照，必须和当前解析器一致。

    解析器一放宽，这两个数就会漂——测试在这里就是为了逼着重跑
    ``tools/harvest_solutions.py --build``，而不是让数据集悄悄过期。
    """
    for r in sols:
        for key, kw in (("parses", {}), ("parses_lenient", {"keep_unknown": True})):
            try:
                parse_shorthand(r["raw"], **kw)
                actual = True
            except Exception:  # noqa: BLE001
                actual = False
            assert actual == r[key], (key, r["raw"])


def test_lenient_mode_covers_almost_everything(sols):
    """宽松模式该把真实语料吃到 95% 以上；掉下来说明解析器退步了。"""
    n = sum(1 for r in sols if r["parses_lenient"])
    assert n / len(sols) >= 0.95, "%d/%d" % (n, len(sols))


def test_per_wave_entries_are_numbered(sols):
    """逐波式条目（W1..W20）的波号要在合理范围内。"""
    waved = [r for r in sols if r["wave"] is not None]
    assert waved, "贴吧阵解贴的逐波轨道应当被收进来"
    assert all(1 <= r["wave"] <= 40 for r in waved)


def test_spawn_type_is_recorded_when_the_source_says_so(sols):
    """出怪分类决定同一个阵该用哪套解，所以是选解的必要条件。

    wiki 原文：慢速关 = 红白同出、刷新较慢；快速关 = 无巨人、刷新较快；
    变速关 = 有红无白（变速前像慢速、变速后像快速）；极速关 = 快速关中的快速关。

    只在来源明说时才填——大多数解没写，那就留 None，不按「多数是慢速关」去猜。
    """
    known = {"慢速关", "变速关", "快速关", "极速关", "白眼关", "红眼关", "自然出怪", None}
    assert {s.get("spawn") for s in sols} <= known
    tagged = [s for s in sols if s.get("spawn")]
    assert tagged, "至少应有一部分解带出怪标注"
    # 同一页里不同出怪的解必须分得开（fe_揽星 同时有慢速关与快速关两套）
    per_page = {}
    for s in tagged:
        per_page.setdefault(s["page"], set()).add(s["spawn"])
    assert any(len(v) > 1 for v in per_page.values()), \
        "整页一个标注说明回溯范围放得太宽，把不同小节混在一起了"
