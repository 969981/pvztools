"""Tests for pvztools.schema.track.shorthand (docs/track-format.md §3)."""
import json
import pathlib
import re
from dataclasses import replace

import pytest

from pvztools.schema.track.shorthand import ShorthandError, dump_shorthand, parse_shorthand

DOCS = pathlib.Path(__file__).resolve().parents[1] / "docs"

SPEC_EXAMPLES = [
    "P6: PP|PP|PPSS|PP|PP|PPSS (6|6|6|6|6|6)",
    "P4: PC|PC|PC|PC 869|869|869|869",
    "ch4: IP-P|IP-P 1738|1738",
    "ch6: P|I-P|P|I-P 601|1150|601|1150",
    "ch5: P|I-P|I-P 601|1500|1500",
    "邻C6u: I-P|I-P|N|P (1975|1975|750|750)",
    "|PP|I-PP|N (6, 21, 9)",
    "P5u: P|P|P|P|P 6|6|6|9|9",
    "ICP-BPD/Pd",
    "PIPIPN",
]


def symbols(wave, half="top"):
    hw = wave.top if half == "top" else wave.bottom
    return [op.symbol for op in hw.ops]


def phases(wave):
    return [op.phase for op in wave.top.ops]


def lengths(track):
    return [w.length_cs for w in track.waves]


# --- §3 examples -------------------------------------------------------------
@pytest.mark.parametrize("text", SPEC_EXAMPLES)
def test_spec_examples_parse(text):
    t = parse_shorthand(text)
    assert t.kind == "shorthand"
    assert t.waves
    assert [w.selector for w in t.waves] == [(i,) for i in range(1, len(t.waves) + 1)]


def test_p6_full_notation():
    t = parse_shorthand("P6: PP|PP|PPSS|PP|PP|PPSS (6|6|6|6|6|6)")
    assert t.rhythm.family == "P" and t.rhythm.param == 6
    assert len(t.waves) == 6
    assert lengths(t) == [600] * 6
    assert symbols(t.waves[2]) == ["PP", "SS"]
    assert not any(w.mirrored for w in t.waves)


def test_p4_fodder_bare_tail():
    t = parse_shorthand("P4: PC|PC|PC|PC 869|869|869|869")
    assert lengths(t) == [869] * 4
    assert [op.kind for op in t.waves[0].top.ops] == ["cob", "fodder"]
    assert t.waves[0].top.ops[1].variant == "hard"
    assert all(w.mirrored for w in t.waves)  # al = 1 < 2


def test_ch4_phases():
    t = parse_shorthand("ch4: IP-P|IP-P 1738|1738")
    assert len(t.waves) == 2
    assert symbols(t.waves[0]) == ["I", "P", "P"]
    assert phases(t.waves[0]) == ["pre", "pre", "post"]
    assert lengths(t) == [1738, 1738]
    assert not t.waves[0].mirrored  # al = 2: full notation per §3.1 rule 1


def test_ch6_mixed_units_are_per_item():
    t = parse_shorthand("ch6: P|I-P|P|I-P 601|1150|601|1150")
    assert lengths(t) == [601, 1150, 601, 1150]
    t2 = parse_shorthand("ch6: P|I-P|P|I-P (6|11.5|6|11.5)")
    assert lengths(t2) == [600, 1150, 600, 1150]


def test_stray_bars_and_spaces_in_lengths():
    t = parse_shorthand("|PP|I-PP|N (6, 21, 9)")
    assert t.rhythm is None
    assert len(t.waves) == 3
    assert lengths(t) == [600, 2100, 900]
    assert [w.mirrored for w in t.waves] == [False, False, False]
    assert "empty waves from stray '|' dropped" in t.meta["normalized_from"]


def test_half_field_single_wave():
    t = parse_shorthand("ICP-BPD/Pd")
    assert len(t.waves) == 1
    w = t.waves[0]
    assert symbols(w) == ["I", "C", "P", "B", "P", "D"]
    assert phases(w) == ["pre", "pre", "pre", "post", "post", "post"]
    assert symbols(w, "bottom") == ["P", "d"]
    assert not w.mirrored


def test_pure_simplified_split():
    t = parse_shorthand("PIPIPN")
    assert [w.raw for w in t.waves] == ["P", "IP", "IP", "N"]
    assert [w.mirrored for w in t.waves] == [True, True, True, False]
    assert "pure 简写 split by accumulated al" in t.meta["normalized_from"]


def test_simplified_ambiguous():
    with pytest.raises(ShorthandError) as ei:
        parse_shorthand("PIPI")
    assert ei.value.code == "SIMPLIFIED_AMBIGUOUS"
    assert isinstance(ei.value, ValueError)


# --- §3.1b tolerance rules ------------------------------------------------
def test_plus_and_fullwidth():
    t = parse_shorthand("邻c6u：I+PP|I+PP|N|PP （2030，2030，750，750）")
    assert t.rhythm.family == "Cu" and t.rhythm.prefix == "邻" and t.rhythm.param == 6
    assert lengths(t) == [2030, 2030, 750, 750]
    assert phases(t.waves[0]) == ["pre", "post"]
    notes = t.meta["normalized_from"]
    assert "'+' -> '-'" in notes and "fullwidth punctuation -> ASCII" in notes


def test_length_qualifiers():
    t = parse_shorthand("C5u: NA|IP-Pd|I-Pd (7.5,25-,20+)")
    assert lengths(t) == [750, 2500, 2000]
    assert t.meta["length_hint"] == [None, "-", "+"]
    t = parse_shorthand("I6b:I3PPDD-PP|I3PPDD-PP|I3PPDD-PP(1361×3),18=16+2+0")
    assert lengths(t) == [1361, 1361, 1361]
    assert any(w["code"] == "ANNOTATION_DROPPED" for w in t.meta["warnings"])
    t = parse_shorthand("I6: I0P-ccP/PD(12s)")
    assert lengths(t) == [1200]
    assert t.waves[0].top.ops[0].symbol == "I0" and t.waves[0].top.ops[0].variant == "ice0"
    t = parse_shorthand("间双核C4：I-N|A|A'a|N,(25|9|9|9|)")
    assert lengths(t) == [2500, 900, 900, 900]
    t = parse_shorthand("I4i: I-Pd|I-Pd, (1560连续冰波)")
    assert lengths(t) == [1560, None]
    assert any(w["code"] == "LENGTH_COUNT_MISMATCH" for w in t.meta["warnings"])


def test_length_range():
    t = parse_shorthand("ch4: I-P|I-P (17.5~19|17.5~19)")
    assert t.waves[0].length_cs is None
    assert t.waves[0].length_range == (1750, 1900)


def test_ice3_io_backtick():
    t = parse_shorthand("I6i：Ice3PD/I-cc-PPd|Ice3PD/I-cc-PPd，(1308|1308)。")
    assert symbols(t.waves[0]) == ["I3", "P", "D"]
    assert t.waves[0].top.ops[0].variant == "ice3"
    assert symbols(t.waves[0], "bottom") == ["I", "c", "c", "PP", "d"]
    assert lengths(t) == [1308, 1308]
    t = parse_shorthand("C2io:PP|I-io")
    assert symbols(t.waves[1]) == ["I", "IO"]
    assert t.waves[1].top.ops[1].kind == "natural"
    t = parse_shorthand("P6:PP|PP|PP|PP|N|N`(6,6,6,6,6,6)")
    assert t.waves[5].top.ops[0].symbol == "N'"
    assert t.waves[5].top.ops[0].variant == "imitater"
    t = parse_shorthand("A₁Aa|N")
    assert symbols(t.waves[0]) == ["A'", "A", "a"]


def test_annotations_dropped():
    t = parse_shorthand("对ch6：Ia-PP|Pc/P|IBb-PA(N)|Pc/P（高坚果） (12,6,12,6)")
    assert t.meta["annotations"] == ["N", "高坚果"]
    codes = [w["code"] for w in t.meta["warnings"]]
    assert codes.count("ANNOTATION_DROPPED") == 2
    assert symbols(t.waves[2]) == ["I", "B", "b", "P", "A"]
    assert lengths(t) == [1200, 600, 1200, 600]


def test_wave_prefix_mode():
    t = parse_shorthand("w1:c(二路)PSD/PDD\nw3:PDD/PDcD\nw19:PSD/PSD")
    assert [w.selector for w in t.waves] == [(1,), (3,), (19,)]
    assert symbols(t.waves[0]) == ["c", "P", "S", "D"]
    assert "二路" in t.meta["annotations"]
    assert t.rhythm is None


def test_unknown_symbol():
    with pytest.raises(ShorthandError) as ei:
        parse_shorthand("Pa|IPa+iPa")
    assert ei.value.code == "UNKNOWN_SYMBOL"


def test_dialect():
    t = parse_shorthand("PA'a|PC", dialect="be2sio4")
    assert t.waves[0].top.ops[2].variant == "light"
    assert t.waves[1].top.ops[1].variant == "soft"
    with pytest.raises(ValueError):
        parse_shorthand("P|P", dialect="nope")


def test_rhythm_split_only_when_name_like():
    t = parse_shorthand("邻C6u I-PP|I-PP|N|PP 1976|1976|750|749")
    assert t.rhythm.raw == "邻C6u"
    assert lengths(t) == [1976, 1976, 750, 749]
    t = parse_shorthand("P5: PP | PP | PP | PP | PP (7, 7, 7, 7, 7)")
    assert len(t.waves) == 5 and lengths(t) == [700] * 5


# --- dump / round trip ----------------------------------------------------
def _strip_raw(track):
    return [replace(w, raw="") for w in track.waves]


@pytest.mark.parametrize("text", SPEC_EXAMPLES)
def test_dump_round_trip(text):
    t1 = parse_shorthand(text)
    dumped = dump_shorthand(t1)
    t2 = parse_shorthand(dumped)
    assert _strip_raw(t1) == _strip_raw(t2)
    assert t1.rhythm == t2.rhythm
    assert dump_shorthand(t2) == dumped


def test_dump_canonical():
    t = parse_shorthand("P6：PP|PP|PPSS|PP|PP|PPSS （6，6，6，6，6，6）")
    assert dump_shorthand(t) == "P6: PP|PP|PPSS|PP|PP|PPSS (6|6|6|6|6|6)"
    assert dump_shorthand(parse_shorthand("PIPIPN")) == "P|IP|IP|N"
    assert dump_shorthand(parse_shorthand("ch6: P|I-P|P|I-P 601|1150|601|1150")) == "ch6: P|I-P|P|I-P (601|1150|601|1150)"
    assert dump_shorthand(parse_shorthand("w1:PSD/PDD w19:PSD/PSD")) == "w1:PSD/PDD w19:PSD/PSD"


# --- corpus ------------------------------------------------------------------
def load_corpus():
    text = (DOCS / "research" / "track-corpus.md").read_text(encoding="utf-8")
    m = re.search(r"```json\s*(\[.*?\])\s*```", text, re.S)
    assert m, "no json fence in corpus"
    return json.loads(m.group(1))


#: Corpus entries the parser is known to reject (§3.1b: unknown symbols are errors).
#: 75: lowercase ``i``; 91: free text ``收尾`` in ops.
#: 62 (``b'`` 后场铲种提前炮) 与 78 (``~`` 波动符) 曾在此：前者由 wiki 的
#: 「一般形式可表示为 I-B'-P|I-B-N，通过轮流铲种两…」坐实含义后补进符号表；
#: 后者原文注「~ 表示可能意外刷新可能不刷」，是不确定性标注而非操作，已在
#: 规范化阶段剥离并留 note。
CORPUS_KNOWN_FAILURES = {75: "UNKNOWN_SYMBOL", 91: "UNKNOWN_SYMBOL"}


def test_corpus_parse_rate():
    corpus = load_corpus()
    assert len(corpus) >= 100
    failures = {}
    for entry in corpus:
        try:
            t = parse_shorthand(entry["track"])
            assert t.waves
        except ShorthandError as exc:
            failures[entry["id"]] = exc.code
    # every failure is pinned: a new one is a regression, a vanished one an (unexpected) fix
    assert failures == CORPUS_KNOWN_FAILURES, {k: v for k, v in failures.items() if CORPUS_KNOWN_FAILURES.get(k) != v}
    assert 1 - len(failures) / len(corpus) >= 0.95


@pytest.fixture(scope="module")
def corpus_by_id():
    return {e["id"]: e["track"] for e in load_corpus()}


def test_corpus_hand_picked(corpus_by_id):
    t = parse_shorthand(corpus_by_id[1])  # P4:PP|PP|PP|PP(9,9,9,9)
    assert len(t.waves) == 4 and lengths(t) == [900] * 4 and t.rhythm.family == "P"

    t = parse_shorthand(corpus_by_id[2])  # S5:I-PP|PP|PP|PP(18,6,6,6)
    assert phases(t.waves[0]) == ["pre", "post"] and lengths(t) == [1800, 600, 600, 600]

    t = parse_shorthand(corpus_by_id[5])  # P6-2I
    assert t.rhythm.suffixes == ("-2I",) and len(t.waves) == 6

    t = parse_shorthand(corpus_by_id[17])  # fullwidth, I1
    assert lengths(t) == [600] * 6 and t.waves[2].top.ops[1].variant == "ice1"

    t = parse_shorthand(corpus_by_id[19])  # P5u cs lengths
    assert lengths(t) == [657, 752, 657, 752, 657]
    assert t.waves[1].top.ops[1].variant == "delay_back"

    t = parse_shorthand(corpus_by_id[23])  # D5: PP|IP-c-PP|IP-c-PP(601|1437|1437)
    assert t.rhythm.family == "?" and lengths(t) == [601, 1437, 1437]
    assert phases(t.waves[1]) == ["pre", "pre", "post", "post"]

    t = parse_shorthand(corpus_by_id[26])  # ch4: I-PSDd/PSD|I-PSDd/PSD (18,18)
    assert t.waves[0].bottom is not None and not t.waves[0].mirrored
    assert lengths(t) == [1800, 1800]

    t = parse_shorthand(corpus_by_id[38])  # I6: I0P-ccP/PD(12s)
    assert lengths(t) == [1200] and t.waves[0].top.ops[0].variant == "ice0"

    t = parse_shorthand(corpus_by_id[41])  # name and track on separate lines
    assert t.rhythm.raw == "P6" and len(t.waves) == 6 and all(w.mirrored for w in t.waves)

    t = parse_shorthand(corpus_by_id[42])  # T4:P|P|P|P
    assert t.rhythm.family == "P" and lengths(t) == [None] * 4

    t = parse_shorthand(corpus_by_id[46])  # 1361×3 + trailing junk
    assert lengths(t) == [1361] * 3

    t = parse_shorthand(corpus_by_id[58])  # |I'-AA'|I-N|(25，25)
    assert len(t.waves) == 2 and lengths(t) == [2500, 2500]
    assert t.waves[0].top.ops[0].variant == "imitater"

    t = parse_shorthand(corpus_by_id[66])  # c5u with '+'
    assert t.rhythm.family == "Cu" and lengths(t) == [2030, 2030, 1250]
    assert phases(t.waves[2]) == ["pre", "post", "post"]

    t = parse_shorthand(corpus_by_id[76])  # AvZ bare tail
    assert lengths(t) == [1976, 1976, 750, 749]

    t = parse_shorthand(corpus_by_id[88])  # per-wave list
    assert t.waves[0].selector == (1,) and t.waves[-1].selector == (19,)
    assert any(w.selector == (9,) for w in t.waves)

    t = parse_shorthand(corpus_by_id[98])  # (20+|15+|6|9)
    assert lengths(t) == [2000, 1500, 600, 900] and t.meta["length_hint"][:2] == ["+", "+"]
    assert symbols(t.waves[0]) == ["a", "IO"]

    t = parse_shorthand(corpus_by_id[112])  # S3-io: I-|PSSN(AA'), (25|10)
    assert symbols(t.waves[0]) == ["I"] and phases(t.waves[0]) == ["pre"]
    assert symbols(t.waves[1]) == ["P", "SS", "N"] and lengths(t) == [2500, 1000]

    t = parse_shorthand(corpus_by_id[138])  # (1560连续冰波)
    assert lengths(t)[0] == 1560


# --- review regressions -----------------------------------------------------
def test_wave_prefix_after_bar():
    t = parse_shorthand("w1:PP|w2:I-PP")
    assert [w.selector for w in t.waves] == [(1,), (2,)]
    assert [op.symbol for op in t.waves[1].top.ops] == ["I", "PP"]


def test_io_alias_glued_to_symbols():
    t = parse_shorthand("ioPP|PPio")
    assert [[op.symbol for op in w.top.ops] for w in t.waves] == [["IO", "PP"], ["PP", "IO"]]


def test_single_wave_ops_with_family_letter_is_not_a_rhythm_name():
    t = parse_shorthand("I3PP 1976")
    assert t.rhythm is None and len(t.waves) == 1 and lengths(t) == [1976]
    assert [op.symbol for op in t.waves[0].top.ops] == ["I3", "PP"]
    # a real rhythm name followed by ops still splits
    assert parse_shorthand("P6 PP|PP (6|6)").rhythm.family == "P"


@pytest.mark.parametrize("cs", [50, 100, 600, 601, 10000, 10100, 12000])
def test_dump_length_round_trips(cs):
    t = parse_shorthand("PP|PP")
    t = replace(t, waves=tuple(replace(w, length_cs=cs) for w in t.waves))
    assert lengths(parse_shorthand(dump_shorthand(t))) == [cs, cs]


def test_normalize_expands_mirrored_waves():
    t = parse_shorthand("P|I-P|I-P|N").normalize()
    assert not any(w.mirrored for w in t.waves)
    assert dump_shorthand(t) == "PP|I-PP|I-PP|N"
    assert [op.al for op in t.waves[0].top.ops] == [2]
    # already-复写 tracks are unchanged
    t2 = parse_shorthand("PP|I-PP|N (6|21|9)")
    assert t2.normalize() == t2


def test_track_to_dict_matches_jsonio():
    from pvztools.schema.track.jsonio import from_dict, to_dict

    t = parse_shorthand("P2: PP|PP (6|6)")
    assert t.to_dict() == to_dict(t) and from_dict(t.to_dict()) == t


def test_interior_empty_wave_is_kept():
    """中间的 ``||`` 是**有意义的空波**，不能当成多余竖线丢掉。

    真实例子：经典十六炮的 S6 解 ``|PD/P|P/PD||PD/P|P/PD|IPP-PP|`` 是 6 波
    循环，第 3 波不操作。丢了它会变成 5 波，之后每一波都提前一波生效。
    """
    t = parse_shorthand("|PD/P|P/PD||PD/P|P/PD|IPP-PP|")
    assert len(t.waves) == 6
    assert symbols(t.waves[2]) == []            # 第 3 波：空
    assert symbols(t.waves[0]) == ["P", "D"]
    # PP 是一个 count=2 的双炮 op，不是两个 P；`-` 体现为 pre/post 相位
    assert symbols(t.waves[5]) == ["I", "PP", "PP"]
    assert phases(t.waves[5]) == ["pre", "pre", "post"]
    assert "interior empty waves kept" in t.meta["normalized_from"]


def test_edge_bars_still_dropped_alongside_interior_empties():
    """首尾的书写习惯竖线照旧剥掉，同时保留中间空波。"""
    t = parse_shorthand("|PP||PP|")
    assert len(t.waves) == 3
    assert symbols(t.waves[1]) == []


def test_single_wave_with_spaced_paren_lengths():
    """单波 + 空格 + 括号波长，不能把操作串误吞成节奏名。

    真实例子（贴吧 [NE] 阵解贴）：``I3Pd-B-PP (1639, 1836)``。
    ``I3Pd-B-PP`` 长得像节奏名（族字母 I + 数字 3），而守卫原先只认**裸**
    波长表 ``1639, 1836``，认不出加了括号的 ``(1639, 1836)``，于是整串操作
    被当成名字丢掉，只剩下括号 → EMPTY。去掉空格反而能过，说明是切分问题。
    """
    t = parse_shorthand("I3Pd-B-PP (1639, 1836)")
    assert symbols(t.waves[0]) == ["I3", "P", "d", "B", "PP"]
    assert t.rhythm is None
    # 同一串不带空格，结果必须一致
    assert parse_shorthand("I3Pd-B-PP(1639, 1836)").waves == t.waves


def test_spaced_paren_lengths_still_allow_real_rhythm_names():
    """修复不能反过来把真的节奏名也吃掉。"""
    t = parse_shorthand("ch4 I-PPd|I-PPd (1738,1738)")
    assert t.rhythm is not None and t.rhythm.family == "ch"
    assert [w.length_cs for w in t.waves] == [1738, 1738]


# --- 局部符号 / 宽松模式 (docs/research/duben-v3.md §1) ---------------------

def test_back_doom_lowercase_n():
    """``n`` = 后场生效的核武。

    贴吧阵解原文：「这里我们用 n 来表示后场生效的核武」，另见「其余核位只得在
    后场 n 与难伤三路的 5-7N 上找补」。运算量同 ``N``。
    """
    t = parse_shorthand("PD/PJn")
    ops = [o for o in t.waves[0].bottom.ops]
    n = [o for o in ops if o.symbol == "n"][0]
    assert (n.kind, n.variant, n.al) == ("doom", "back", 2)


def test_local_symbols_declare_per_track_meanings():
    """轨道读本 §2.5.1 说小写字母是「非常规操作（具体阵型具体解释）」。

    所以 ``s`` / ``H`` / ``0`` 这类符号的含义**属于某一篇阵解**，不能进全局
    符号表；由调用方随轨道一起声明。
    """
    t = parse_shorthand("Is/I3PH-cB0-PP 1799",
                        local_symbols="s=cob:sync_back, H=cob:delay, 0=none@0")
    syms = {o.symbol: o for w in t.waves for h in (w.top, w.bottom) if h for o in h.ops}
    assert (syms["s"].kind, syms["s"].variant) == ("cob", "sync_back")
    assert (syms["H"].kind, syms["H"].variant) == ("cob", "delay")
    assert syms["0"].al == 0                     # 显式声明为「无」
    assert t.meta["warnings"] == []              # 声明齐全就不该再报未知
    assert t.meta["local_symbols"] == ["0", "H", "s"]


def test_local_symbols_reject_unknown_kind():
    with pytest.raises(ValueError, match="unknown kind"):
        parse_shorthand("PP", local_symbols="x=bogus")


def test_keep_unknown_degrades_instead_of_failing():
    """一个看不懂的字母不该让整条轨道作废。"""
    with pytest.raises(ShorthandError):
        parse_shorthand("I3PPDD-BB-PP0cccDD 1988")
    t = parse_shorthand("I3PPDD-BB-PP0cccDD 1988", keep_unknown=True)
    unknown = [o for w in t.waves for h in (w.top, w.bottom) if h
               for o in h.ops if o.kind == "unknown"]
    assert [o.symbol for o in unknown] == ["0"]
    assert all(o.al == 0 for o in unknown)       # 绝不能假装刷新
    # 且必须留下痕迹，不能静默
    assert any(w["code"] == "UNKNOWN_SYMBOL" for w in t.meta["warnings"])


# --- 内联落点与分隔符方言 ---------------------------------------------------

def test_inline_landing_spot():
    """``N(5-8)`` = 核落在 5 路 8 列。

    这一段和波长表的字符集重叠（都是数字加 ``-``），早先会被读成波长而报
    LENGTH_SYNTAX；而且 ``-`` 与 ``/`` 也是过渡符/分场符，切分时必须跳过括号。
    """
    t = parse_shorthand("cPDD/PDD-N(5-7)")
    tgt = [o for w in t.waves for h in (w.top, w.bottom) if h for o in h.ops if o.target]
    assert len(tgt) == 1
    assert tgt[0].symbol == "N"
    assert tgt[0].target.rows == (5,) and tgt[0].target.col == 7.0
    # 括号没被 '-' 劈开：下半场仍是 PDD 之后接 N
    assert [o.symbol for o in t.waves[0].bottom.ops] == ["P", "DD", "N"]


def test_slash_as_length_separator():
    t = parse_shorthand("PP|I-PP|PP|PP|I-PP|N 6/14/6/6/14/6")
    assert [w.length_cs for w in t.waves] == [600, 1400, 600, 600, 1400, 600]


def test_slash_and_comma_as_wave_separator():
    """一波最多两个半场，所以三个以上的斜杠只能是分波符。"""
    assert len(parse_shorthand("BBPP/BBPP/BBPP/BBPP").waves) == 4
    assert len(parse_shorthand("PAD,PPD,PPD,ND").waves) == 4
    # 单个斜杠仍是分场符
    t = parse_shorthand("PD/PSSS")
    assert len(t.waves) == 1 and t.waves[0].bottom is not None


def test_wave_prefix_keeps_slash_as_half_separator():
    """``wN:`` 逐波模式里每个波自带半场，斜杠不能被当成分波符。"""
    t = parse_shorthand("w1:PSD/PDD w19:PSD/PSD")
    assert [w.selector for w in t.waves] == [(1,), (19,)]
    assert all(w.bottom is not None for w in t.waves)


# --- §3.1b 容错：语料里真出现过的写法 -------------------------------------

def test_double_apostrophe_is_a_second_alternate():
    """``P''`` / ``d''`` —— 撇号可以叠，表示第二个替代变体。

    真实例子（wiki 无炮页）：``I-b'b-BCCP''AA'|I-b-BCCN``。只认单撇号的话
    整条解析失败，而这一条里 18 处双撇号都会连累各自整条轨道。
    """
    t = parse_shorthand("I-b'b-BCCP''AA'|I-b-BCCN")
    syms = {o.symbol: o for w in t.waves for h in (w.top, w.bottom) if h for o in h.ops}
    assert syms["P''"].kind == "cob"
    assert syms["P''"].variant == "replant_2"      # 由 P' (replant) 派生
    assert syms["b'"].variant == "before_back_replant"


def test_ice_spelled_out():
    """``ICE2`` / ``ICE-3`` / ``Ice3`` 都是 ``I2`` / ``I3`` 的写法。"""
    for text, variant in [("ICE2", "ice2"), ("ICE-3", "ice3"),
                          ("Ice3", "ice3"), ("ICE", None)]:
        # 不能直接拼 "ICE-3PP"——中间那个 '-' 会被读成过渡符
        t = parse_shorthand("PP|" + text + "PP")
        assert t.waves[1].top.ops[0].kind == "ice"
        assert t.waves[1].top.ops[0].variant == variant, text


def test_cob_digit_index_but_not_zero():
    """``B1`` / ``PSD2`` 的数字是炮的编号（§3 文法的「数字后缀」）。

    炮的编号是 1 基，所以下标只收 ``[1-9]``——``PP0`` 里的 ``0`` 必须留给
    局部符号声明，不能被当成「第 0 门炮」吞掉。
    """
    t = parse_shorthand("I-B1-B2-PSD1")
    assert [o.symbol for o in t.waves[0].top.ops] == ["I", "B1", "B2", "P", "S", "D1"]
    assert all(o.kind in ("ice", "cob") for o in t.waves[0].top.ops)
    with pytest.raises(ShorthandError):                 # 0 不是下标
        parse_shorthand("I3PPDD-BB-PP0cccDD 1988")


def test_per_phase_half_fields():
    """``Ia/P-c-Pd/PD`` —— 每个过渡段各带上下半场。

    普通写法一波只有一个 ``/``；过渡段多时每段都可能自带 ``/``。原先一律按
    「一波最多一个 ``/``」报错，整条丢掉。
    """
    t = parse_shorthand("A'-Bc-PPDD|Ia/P-c-Pd/PD (6,16+,14-)")
    w = t.waves[1]
    assert w.bottom is not None and w.top.ops and w.bottom.ops
    assert [o.symbol for o in w.bottom.ops] == ["P", "P", "D"]
    assert "segments without '/' placed in the upper half" in t.meta["normalized_from"]


def test_tilde_and_brackets_are_stripped_with_a_note():
    """``~`` 原文注「可能意外刷新可能不刷」，``[PP]`` 的方括号含义原帖未说明。

    两者都不是操作；剥掉后其余部分照常成立，但必须留痕。
    """
    t = parse_shorthand("PP~|NADD(2032,1632+,1632-)")
    assert len(t.waves) == 2
    assert any("~" in n for n in t.meta["normalized_from"])

    t2 = parse_shorthand("IPP-B-[PP]DD 1540")
    assert [o.symbol for o in t2.waves[0].top.ops] == ["I", "PP", "B", "PP", "DD"]
    assert "brackets stripped from ops" in t2.meta["normalized_from"]


def test_approximate_length_and_bar_before_lengths():
    """``(~1400×3)`` 的前导 ``~`` 是「约」；``|`` 也能隔开操作串与裸波长表。

    ``~`` 与范围符不同：范围写作 ``539~619``（两个数），前导 ``~`` 只是「约」。
    """
    t = parse_shorthand("I3PPDD-PP|I3PPDD-PP|I3PPDD-PP(~1361×3)")
    assert [w.length_cs for w in t.waves] == [1361, 1361, 1361]
    assert parse_shorthand("I3PPDD-PP(~1400)").waves[0].length_cs == 1400
    t2 = parse_shorthand("I-PPP|I-PPP|PPP|15 15 6")
    assert [w.length_cs for w in t2.waves] == [1500, 1500, 600]


def test_comma_as_wave_separator_only_when_unambiguous():
    """少数写法用逗号代替 ``|`` 分波：``BNDD,PPA'ddcc,1550/...``。

    只在完全没有 ``|`` 且每段都能整段 token 化时才这样读——否则波长表里的
    逗号会被误当成分波符。
    """
    t = parse_shorthand("PAD,PPD,PPD,PPD,ND")
    assert len(t.waves) == 5
    assert "',' read as wave separator" in t.meta["normalized_from"]
    # 波长表里的逗号不受影响
    assert [w.length_cs for w in parse_shorthand("PP|PP (6,6)").waves] == [600, 600]


# --- 「操作行数及时机」（wiki 逐波写法） ------------------------------------

def test_rows_string_gives_每炮_landing_row():
    """wiki 阵型:de_二十炮 原文：

        下文轨道后若存在括弧，则内容依次表示操作行数及时机。

    数字是**每门炮**一位，不是每个操作——``PP`` 是一个符号两门炮，吃两位。
    垫材 ``C`` 与冰 ``I`` 不占位（``PPSSDA-C(242414)`` 是 7 个操作 6 位数字，
    ``IPP-NHH,1150(24224)`` 含 I 共 5 个操作 5 位数字）。
    """
    t = parse_shorthand("IPP-PPDH,1149(241414)", local_symbols="H=cob:delay")
    ops = [o for w in t.waves for h in (w.top,) for o in h.ops]
    assert t.waves[0].length_cs == 1149                  # 1149 是波长，不是行数
    assert ops[0].symbol == "I" and ops[0].target is None
    assert [o.target.rows for o in ops[1:]] == [(2, 4), (1, 4), (1,), (4,)]

    t2 = parse_shorthand("PPSSDA-C(242414)")
    tgt = [o.target.rows for w in t2.waves for h in (w.top,) for o in h.ops if o.target]
    assert tgt == [(2, 4), (2, 4), (1,), (4,)]           # C 不占位


def test_rows_and_times_split_by_half():
    """第二组括号是时机：逗号分操作、``/`` 分上下半场、``+N`` 是相对时刻。"""
    t = parse_shorthand("PSD/Pd,(12144),(240,240,359/241,+264)")
    w = t.waves[0]
    top = [(o.symbol, o.target.rows, o.effect_cs, o.relative) for o in w.top.ops]
    bot = [(o.symbol, o.target.rows, o.effect_cs, o.relative) for o in w.bottom.ops]
    assert top == [("P", (1,), 240, False), ("S", (2,), 240, False), ("D", (1,), 359, False)]
    assert bot == [("P", (4,), 241, False), ("d", (4,), 264, True)]


def test_rows_string_not_confused_with_a_wave_length():
    """行数串与波长表的字符集重叠，靠三点区分：无分隔符、长度 >= 5、每位在 1..6。

    ``(1738)`` 里有 7 和 8，``(1150)`` 里有 0，都必须仍然读成波长。
    """
    assert parse_shorthand("I3PP-PP(1738)").waves[0].length_cs == 1738
    assert parse_shorthand("I3PP-PP(1150)").waves[0].length_cs == 1150
    # 位数不够 5 位的也不当行数
    assert parse_shorthand("PP(1234)").waves[0].length_cs == 1234


def test_rows_count_mismatch_is_reported_not_guessed():
    """数字个数对不上炮数时宁可不贴，也不能错位贴上去。"""
    t = parse_shorthand("PP-PP(24141)")          # 4 门炮却给了 5 位
    assert all(o.target is None for w in t.waves for h in (w.top,) for o in h.ops)
    assert any(w["code"] == "ROWS_COUNT" for w in t.meta["warnings"])


# --- PHP 轨道语言体系（dialect="php"）---------------------------------------
# Crescebdo《PHP轨道语言体系》bilibili cv11808878；见 docs/research/xinguidao.md §1。

def test_php_dialect_parses_the_authors_own_examples():
    """原文给的三个实例必须能解析。"""
    for raw in ("IS-PD | PPH | IS-PD | PPH",
                "Is-PH | PD | Is-PH | PD",
                "ISb-PD | I-P'd | PPHA' | PD | P''AN | b-Pd",
                "ISB-PH | A'PPA | PPH | ISB-PH | PNH | PPH"):
        t = parse_shorthand(raw, dialect="php")
        assert t.waves and all(w.top.ops for w in t.waves)


def test_php_h_is_a_solid_hit_interception():
    """``H``（hurt）= 炸实拦截，``D`` = 炸虚拦截。

    显式分波——裸串 ``PPH`` 会触发 §3.1 的简写按运算量切波（``PP`` 自己就满
    2 al，独占一波），测不到同一波里 PP 与 H 并存。
    """
    t = parse_shorthand("PPH|PP", dialect="php")
    kinds = {o.symbol: o.variant for o in t.waves[0].top.ops}
    assert kinds["H"] == "intercept_hurt"
    assert parse_shorthand("PD|PP", dialect="php").waves[0].top.ops[-1].variant \
        == "intercept_virtual"


def test_php_case_distinguishes_solid_from_virtual():
    """大写炸实、小写炸虚——分离炮 B/b 与热过渡炮 S/s 都遵循这条。"""
    t = parse_shorthand("BbSs|PP", dialect="php")
    got = [o.variant for o in t.waves[0].top.ops]
    assert got == ["separate_hurt", "separate_virtual",
                   "transition_hurt", "transition_virtual"]


def test_php_redefines_S_so_it_must_stay_a_separate_dialect():
    """``S`` 在两套体系里含义不同，不能并进默认符号表。

    读本 / 白菜方言里 ``S`` 是同步炮；PHP 原文明写「取消 S 作为同步炮的含义」，
    改指热过渡炮（separate）。合表会让同一个字母自相矛盾。
    """
    from pvztools.schema.track.symbols import lookup
    assert lookup("S", "duben").variant == "sync"
    assert lookup("S", "php").variant == "transition_hurt"
    # 反过来，H 只在 PHP 里有定义
    with pytest.raises(ValueError):
        lookup("H", "duben")


def test_php_parses_the_de_twenty_cob_wiki_solution():
    """wiki 阵型:de_二十炮 的阵解作者就是渐强，那页用的正是 PHP 的 H。"""
    t = parse_shorthand("IPP-PPDH,1149(241414)", dialect="php")
    assert t.waves[0].length_cs == 1149
    ops = t.waves[0].top.ops
    assert [o.symbol for o in ops] == ["I", "PP", "PP", "D", "H"]
    # 「操作行数」串按**门**分配，不是按操作：241414 六位对应
    # PP(2门) + PP(2门) + D + H，所以双炮拿到两个行号。
    assert [o.target.rows if o.target else None for o in ops] == [
        None, (2, 4), (1, 4), (1,), (4,)]
