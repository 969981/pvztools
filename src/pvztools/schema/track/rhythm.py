"""Rhythm-name parser (docs/track-format.md §3.2).

A rhythm name such as ``P6`` ``ch5`` ``邻C6u`` ``C6i*`` ``P6-2I`` ``C4-io`` is
decomposed into :class:`RhythmName(family, param, prefix, suffixes)`.

Families (``docs/research/track-corpus.md`` "Rhythm-name grammar"):

* ``P`` / ``S`` / ``C`` / ``ch`` / ``I`` — as written (case-insensitive);
* ``Cu`` — a ``C`` name whose first suffix letter is ``u`` (night double-ice
  series, the ``u`` is part of the class name and is *not* repeated in
  ``suffixes``);
* ``T`` is the legacy spelling of ``P`` and is mapped to ``P``;
* ``I`` — 白昼 I 系节奏（《新轨道读本 5》4.2~4.4）：**白昼用双冰、但不以炮
  CD 为循环长度且涉及复用**的节奏。``I`` 取自 Ice。后缀 ``i`` 表示*连续冰波*
  （每一波都是冰波），如 ``I4i`` ``I6i``。参数由「最接近 3475 的循环节数量」
  确定（见 :func:`~pvztools.schema.track.reuse.i_series_param`）——同一串操作
  本可记成 I4i 或 I6i，这条约定消除歧义，并使 I6i 必为正数复用、I4i 必为负数
  复用；
* anything else (``D4``, ``N6``, free text) → family ``"?"`` with ``raw`` kept.

Parsing never raises.
"""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

from .ast import RhythmName

__all__ = ["parse_rhythm_name", "looks_like_rhythm_name", "RHYTHM_RE"]

# prefix = everything before the first ASCII letter (Chinese words, spaces)
# family = ch | one of P C S I T D N ; param = digits ; rest = suffix soup
#
# 前缀不是装饰，它说明**两个冰波在循环里的相对位置**
# （《新轨道读本 4》「C8u 的三种形式」）：
#
#   邻  冰波邻接   邻C8u: I-PP | I-PP | AJa | PP  | N | PP
#   间  冰波间隔   间C8u: I-PP | PP   | I-PP| PP  | N | PP
#   对  冰波对称   对C8u: I-PP | AJa  | PP  | I-PP| N | PP
#
# 同一个族、同一个参数，前缀不同就是不同的解——排冰和用卡的位置全变了。
#
# **为什么前缀要紧**（《新轨道读本 4》4.x、5.1）：拦截阵里「减速波 → 加速波」
# 的片段是有成本的（要协调减速三血红，见 timing.unified_intercept_ok）。
# 邻 ch6（减、减、加、加）每循环只有一个这样的片段，对 ch6（减、加、减、加）
# 有两个——原文的对称十六炮选邻不选对，是为省运算量，不是审美。
RHYTHM_RE = re.compile(
    r"^(?P<prefix>[^A-Za-z]*?)\s*(?P<family>ch|[PCSITDN])(?P<param>\d+)?(?P<rest>.*)$",
    re.IGNORECASE,
)

_KNOWN_FAMILIES = ("P", "C", "S", "ch", "I")
_LEGACY_FAMILIES = {"T": "P"}


def looks_like_rhythm_name(text: str) -> bool:
    """True when ``text`` is plausibly a rhythm name (used by the shorthand
    parser to decide whether the part before ``:`` / the first word is a name
    rather than operations). Requires a family letter followed by a digit and
    forbids wave separators."""
    s = text.strip()
    if not s or len(s) > 16 or "|" in s or "/" in s:
        return False
    m = RHYTHM_RE.match(s)
    if not m or m.group("param") is None:
        return False
    rest = m.group("rest")
    # suffix soup may only contain letters, '*', '-', digits and spaces
    return re.fullmatch(r"[A-Za-z0-9*\-\s]*", rest) is not None


def _split_suffixes(rest: str) -> Tuple[List[str], bool]:
    """Split the suffix soup after the param into tokens.

    Returns ``(suffixes, leading_u)`` where ``leading_u`` is True when the
    first letter-suffix is ``u`` (needed for the ``Cu`` family decision).
    """
    parts = rest.strip().split("-")
    head = parts[0].strip()
    suffixes: List[str] = []
    pos = 0
    while pos < len(head):
        ch = head[pos]
        if head[pos : pos + 2].lower() == "io":
            suffixes.append("io")
            pos += 2
        elif ch.isspace():
            pos += 1
        else:
            suffixes.append(ch.lower() if ch.isalpha() else ch)
            pos += 1
    leading_u = bool(suffixes) and suffixes[0] == "u"
    for seg in parts[1:]:
        seg = seg.strip()
        if not seg:
            continue
        low = seg.lower()
        if low == "io":
            suffixes.append("-io")
        elif re.fullmatch(r"\d*[in]", low):
            # -N / -2I / -3I : card-count suffixes are upper-cased
            suffixes.append("-" + low.upper())
        else:
            suffixes.append("-" + seg)
    return suffixes, leading_u


def parse_rhythm_name(text: str) -> RhythmName:
    """Parse a rhythm name (§3.2). Case-insensitive; never raises.

    >>> parse_rhythm_name("邻C6u")
    RhythmName(family='Cu', param=6, prefix='邻', suffixes=(), raw='邻C6u')
    >>> parse_rhythm_name("ch4-N").suffixes
    ('-N',)
    """
    raw = text.strip()
    m = RHYTHM_RE.match(raw)
    if not m:
        return RhythmName(family="?", param=None, prefix="", suffixes=(), raw=raw)
    prefix = "".join(m.group("prefix").split())
    fam = m.group("family")
    family = "ch" if fam.lower() == "ch" else fam.upper()
    family = _LEGACY_FAMILIES.get(family, family)
    param: Optional[int] = int(m.group("param")) if m.group("param") else None
    suffixes, leading_u = _split_suffixes(m.group("rest"))
    if family == "C" and leading_u:
        family = "Cu"
        suffixes = suffixes[1:]
    if family not in _KNOWN_FAMILIES and family != "Cu":
        family = "?"
    return RhythmName(
        family=family,
        param=param,
        prefix=prefix,
        suffixes=tuple(suffixes),
        raw=raw,
    )
