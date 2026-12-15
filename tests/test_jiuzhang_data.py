"""Tests for the bundled 《九章阵华录》 deck, ``pvztools/data/jiuzhang.json``。"""
import collections

import pytest

from pvztools.data import (
    jiuzhang_path,
    load_jiuzhang,
    load_jiuzhang_raw,
    load_lineups,
)

SUITS = {"黑桃", "红桃", "梅花", "方块", "大王", "小王"}
DECKS = {"地球文明", "地外文明"}
SCENES = {"DE", "NE", "PE", "FE", "RE", "ME", None}


@pytest.fixture(scope="module")
def cards():
    return load_jiuzhang()


def test_bundled_file_is_present_and_attributed():
    assert jiuzhang_path().is_file()
    doc = load_jiuzhang_raw()
    assert "5272254427" in doc["source"]        # 原帖必须留着
    assert doc["license_note"] and doc["format"]


def test_two_full_decks_of_54(cards):
    """两副扑克，每副 54 张（52 + 双王），一张不多一张不少。"""
    assert len(cards) == 108
    per = collections.Counter(c["deck"] for c in cards)
    assert set(per) == DECKS
    assert per["地球文明"] == 54 and per["地外文明"] == 54


def test_every_card_id_appears_once_per_deck(cards):
    """同一副里牌号不能重复——早先按牌号去重会把两副塌成一副。"""
    for deck in DECKS:
        ids = [c["card"] for c in cards if c["deck"] == deck]
        assert len(ids) == len(set(ids)) == 54
        assert "RJ" in ids and "BJ" in ids


def test_suits_ranks_and_scenes_are_known(cards):
    assert {c["suit"] for c in cards} <= SUITS
    assert {c["scene"] for c in cards} <= SCENES
    assert [c["index"] for c in cards] == list(range(108))


def test_lineup_backrefs_resolve(cards):
    lineups = load_lineups()
    linked = [c for c in cards if c["lineup_index"] is not None]
    assert len(linked) >= 80, "对上目录的应该是大多数"
    for c in linked:
        assert lineups[c["lineup_index"]]["name"] == c["lineup_name"]
        assert c["match"] in ("exact", "loose", "face")
    for c in cards:
        if c["lineup_index"] is None:
            assert c["lineup_name"] is None and c["match"] is None


def test_scene_prefix_is_split_off_the_name(cards):
    """卡面写「白昼后置四炮」，场地前缀要拆成 scene=DE、名字 后置四炮。"""
    by = {(c["deck"], c["card"]): c for c in cards}
    c = by[("地球文明", "D4")]
    assert c["lineup"] == "白昼后置四炮"
    assert c["scene"] == "DE" and c["lineup_name"] == "后置四炮"


def test_scene_matched_backrefs_agree_on_scene(cards):
    """精确匹配的条目，场地必须和目录里那一条一致——否则就是配错了阵。"""
    lineups = load_lineups()
    for c in cards:
        if c["match"] == "exact" and c["scene"]:
            assert lineups[c["lineup_index"]]["scene"] == c["scene"], c["lineup"]


def test_cards_carry_the_editorial_note(cards):
    """卡面评述是这份数据的价值所在（阵的地位、首创了什么），不能只剩名字。"""
    noted = [c for c in cards if c["note"]]
    assert len(noted) >= 100
    joker = [c for c in cards if c["deck"] == "地球文明" and c["card"] == "RJ"][0]
    assert joker["lineup_name"] == "二十四炮"
    assert "万阵之王" in joker["note"]


def test_groups_cover_both_decks():
    groups = load_jiuzhang_raw()["groups"]
    decks = {k.split("|", 1)[0] for k in groups}
    assert decks == DECKS
    assert "地球文明|日月同辉" in groups and "地外文明|另辟六合" in groups


def test_endless_rule_and_its_two_exceptions(cards):
    """「极限」角标的语义与作者点名的两个例外。

    原帖 Q&A：不加角标的阵型均可无尽，加角标的**在无视阳光的前提下**才能循环。
    角标只画在卡图上、正文里没有，所以这里只存规则本身，不逐张标注——能标的
    只有作者明确点名的两个例外。
    """
    doc = load_jiuzhang_raw()
    assert "无视阳光" in doc["reading_notes"]["endless_rule"]
    ex = {(e["deck"], e["card"]): e for e in doc["exceptions"]}
    assert ex[("地外文明", "D2")]["lineup"] == "雾夜全明星八炮"
    assert ex[("地外文明", "D9")]["lineup"] == "白昼孔明无炮"
    flagged = [c for c in cards if c.get("endless_exception")]
    assert len(flagged) == 2
    assert {(c["deck"], c["card"]) for c in flagged} == set(ex)


def test_editorial_metadata_is_present():
    """作者署名与版本沿革属于署名要求的一部分，不能只留卡面。"""
    doc = load_jiuzhang_raw()
    assert doc["staff"]["制作"] == ["czmppppp", "平渊"]
    assert doc["artists"]["czmppppp"] == 17
    assert sum(doc["artists"].values()) >= 90
    assert doc["revisions"][0]["ver"] == "V1.0.1"
    assert all("ver" in r for r in doc["revisions"])
    assert "3C八炮" in doc["beginner_friendly"]


def test_all_108_carry_card_face_data(cards):
    """108 张卡图已逐张读过。

    卡面右下角印着权威的 ``[场地]. 阵名``，比正文里带中文场地前缀的写法可靠；
    右下角还可能盖着斜章。
    """
    assert all(c["face_scene"] and c["face_name"] for c in cards)
    assert all(c["face_scene"] == c["scene"] for c in cards)
    assert all(c["image"] for c in cards)
    by = {(c["deck"], c["card"]): c for c in cards}
    e, a = "地球文明", "地外文明"
    assert (by[(e, "RJ")]["face_scene"], by[(e, "RJ")]["face_name"]) == ("PE", "二十四炮")
    assert (by[(e, "C4")]["face_scene"], by[(e, "C4")]["face_name"]) == ("RE", "#四炮")
    # 两副的同号卡是不同的阵——早先按牌号去重会把两副塌成一副
    assert by[(a, "RJ")]["face_name"] == "饲养海豚"
    assert by[(a, "CK")]["face_scene"] == "ME"


KNOWN_STAMPS = {"极限", "挂机", "易", "僵尸", "墓碑", None}


def test_stamps_are_read_off_the_cards(cards):
    """角标只能看图得到——正文里一个字都没有。

    红「极限」=需无视阳光才能循环；蓝「挂机」=可自动化；绿「易」=易上手；
    另有僵尸头（植尸互动）与墓碑（借墓碑机制）两种图形章。
    """
    assert {c["stamp"] for c in cards} <= KNOWN_STAMPS
    by = {(c["deck"], c["card"]): c["stamp"] for c in cards}
    assert by[("地球文明", "BJ")] == "挂机"      # 智能无炮
    assert by[("地球文明", "CK")] == "极限"      # RE 二十炮
    assert by[("地外文明", "H3")] == "易"        # 后置八炮靠天开局
    assert by[("地外文明", "RJ")] == "僵尸"      # 饲养海豚，开植尸互动先河
    assert by[("地外文明", "S2")] == "墓碑"      # 生死劫，借墓碑机制


def test_qa_exceptions_are_stamped_extreme(cards):
    """问答点名的两个例外，卡面上确实盖着「极限」章——图文对得上。"""
    by = {(c["deck"], c["card"]): c for c in cards}
    for key in (("地外文明", "D2"), ("地外文明", "D9")):
        assert by[key]["stamp"] == "极限"
        assert by[key]["endless_exception"]
