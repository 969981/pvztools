"""Tests for pvztools.schema.track.fromlineup（阵容 -> ExpandContext）。"""
import pytest

from pvztools.data import load_lineups
from pvztools.schema.track import expand, parse_shorthand
from pvztools.schema.track.fromlineup import (
    cob_positions,
    context_for_lineup,
    fodder_rows,
    ice_slots,
)


@pytest.fixture(scope="module")
def lineups():
    return load_lineups()


def pick(lineups, name, scene):
    hit = [x for x in lineups if x["name"] == name and x["scene"] == scene]
    assert hit, (name, scene)
    return hit[0]


def test_cob_positions_match_the_name(lineups):
    """经典八炮就该有 8 门炮；二十四炮 24 门。"""
    assert len(cob_positions(pick(lineups, "经典八炮", "PE"))) == 8
    assert len(cob_positions(pick(lineups, "二十四炮", "PE"))) == 24


def test_containers_and_shells_do_not_occupy_a_cell(lineups):
    """莲叶/花盆上面还要种东西，南瓜是套在植物外面的。

    把它们算成占位，几乎每一格都「有人」，垫材行会全空——这正是之前
    展开时刷出 700 多条 FODDER_NO_ROW 的原因。
    """
    lu = pick(lineups, "二十四炮", "PE")          # 满炮 + 13 张莲叶
    rows = fodder_rows(lu)
    assert rows, "满炮阵后场仍应有垫材行"
    assert set(rows) <= set(range(1, 7))


def test_context_is_complete_and_scene_checked(lineups):
    lu = pick(lineups, "经典八炮", "PE")
    ctx = context_for_lineup(lu)
    assert ctx.scene == "PE"
    assert ctx.cob_positions == cob_positions(lu)
    assert ctx.ice_slots == ice_slots(lu)
    assert ctx.fodder_rows == fodder_rows(lu)
    with pytest.raises((ValueError, KeyError)):
        context_for_lineup(lu, scene="ZZ")


def test_overrides_pass_through(lineups):
    ctx = context_for_lineup(pick(lineups, "经典八炮", "PE"), default_cob_col=8.0)
    assert ctx.default_cob_col == 8.0
    assert ctx.cob_positions                       # 其余仍然自动填好


def test_filling_the_context_removes_the_fodder_diagnostic(lineups):
    """给全上下文之后，FODDER_NO_ROW 应当消失——那本来就不是解的问题。"""
    lu = pick(lineups, "二十二炮", "PE")
    track = parse_shorthand("P6-I: Pcc/PSD|Pcc/PSD|Pcc/PSD|Pcc/PSD|Pcc/PSD|PPI（6,6,6,6,6,6）")
    bare = expand(track, context_for_lineup(lu).__class__(scene=lu["scene"]))
    full = expand(track, context_for_lineup(lu))
    codes_bare = {d.code for d in bare.issues}
    codes_full = {d.code for d in full.issues}
    assert "FODDER_NO_ROW" in codes_bare
    assert "FODDER_NO_ROW" not in codes_full
