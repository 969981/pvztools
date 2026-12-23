"""Operation symbol table shared by the shorthand and .pvzt parsers.

See docs/track-format.md §2. A symbol token is one of:
    P p P' PP S B b D d DD BB A A' a J W N N' I I' I1..I4 C c IO
Dialects only change how ambiguous letters are read.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Mapping, Optional, Tuple

from .ast import (
    KIND_ASH,
    KIND_COB,
    KIND_DOOM,
    KIND_FODDER,
    KIND_ICE,
    KIND_NATURAL,
    KIND_UNKNOWN,
)

__all__ = [
    "DIALECTS",
    "DEFAULT_DIALECT",
    "SymbolInfo",
    "UNKNOWN_INFO",
    "lookup",
    "parse_local_symbols",
    "tokenize_ops",
    "SYMBOL_RE",
]

DIALECTS = ("duben", "baicai", "be2sio4", "php")
DEFAULT_DIALECT = "duben"


@dataclass(frozen=True)
class SymbolInfo:
    kind: str
    variant: Optional[str]
    count: int  # number of cobs / cards this token stands for
    al_each: int  # 运算量 per unit


# base table, dialect-independent entries
_BASE: Dict[str, SymbolInfo] = {
    "P": SymbolInfo(KIND_COB, None, 1, 1),
    "PP": SymbolInfo(KIND_COB, None, 2, 1),
    "p": SymbolInfo(KIND_COB, "replant", 1, 1),
    "P'": SymbolInfo(KIND_COB, "replant", 1, 1),
    "S": SymbolInfo(KIND_COB, "sync", 1, 1),
    "SS": SymbolInfo(KIND_COB, "sync", 2, 1),
    "B": SymbolInfo(KIND_COB, "before", 1, 1),
    "BB": SymbolInfo(KIND_COB, "before", 2, 1),
    "b": SymbolInfo(KIND_COB, "before_back", 1, 1),
    # 铲种提前炮：wiki「一般形式可表示为 I-B'-P|I-B-N，通过轮流铲种两…」
    # 与 P'/p（铲种炮）同理，撇号表示这一发是铲了重种出来的。
    "B'": SymbolInfo(KIND_COB, "before_replant", 1, 1),
    "b'": SymbolInfo(KIND_COB, "before_back_replant", 1, 1),
    "D": SymbolInfo(KIND_COB, "delay", 1, 1),
    "DD": SymbolInfo(KIND_COB, "delay", 2, 1),
    "d": SymbolInfo(KIND_COB, "delay_back", 1, 1),
    "A": SymbolInfo(KIND_ASH, "cherry", 1, 1),
    "A'": SymbolInfo(KIND_ASH, "jalapeno", 1, 1),
    "J": SymbolInfo(KIND_ASH, "jalapeno", 1, 1),
    "W": SymbolInfo(KIND_ASH, "squash", 1, 1),
    "N": SymbolInfo(KIND_DOOM, None, 1, 2),
    "N'": SymbolInfo(KIND_DOOM, "imitater", 1, 2),
    # 后场核：贴吧阵解原文「这里我们用 n 来表示后场生效的核武」，另见
    # 「其余核位只得在后场 n 与难伤三路的 5-7N 上找补」。运算量同 N。
    "n": SymbolInfo(KIND_DOOM, "back", 1, 2),
    "I": SymbolInfo(KIND_ICE, None, 1, 0),
    "I'": SymbolInfo(KIND_ICE, "imitater", 1, 0),
    "I1": SymbolInfo(KIND_ICE, "ice1", 1, 0),
    "I2": SymbolInfo(KIND_ICE, "ice2", 1, 0),
    "I3": SymbolInfo(KIND_ICE, "ice3", 1, 0),
    "I4": SymbolInfo(KIND_ICE, "ice4", 1, 0),
    "IO": SymbolInfo(KIND_NATURAL, None, 1, 1),
}

# dialect-specific readings of 'a' and 'C' / 'c'
_DIALECT: Dict[str, Dict[str, SymbolInfo]] = {
    "duben": {
        "a": SymbolInfo(KIND_ASH, "squash", 1, 1),
        "C": SymbolInfo(KIND_FODDER, "hard", 1, 0),
        "c": SymbolInfo(KIND_FODDER, "soft", 1, 0),
    },
    "baicai": {
        "a": SymbolInfo(KIND_ASH, "squash", 1, 1),
        "C": SymbolInfo(KIND_FODDER, "soft", 1, 0),
        "c": SymbolInfo(KIND_FODDER, "soft", 1, 0),
    },
    "be2sio4": {
        "a": SymbolInfo(KIND_ASH, "light", 1, 1),  # 辣椒/窝瓜/土豆雷
        "C": SymbolInfo(KIND_FODDER, "soft", 1, 0),
        "c": SymbolInfo(KIND_FODDER, "soft", 1, 0),
    },
    # PHP 轨道语言体系（Crescebdo / 渐强，bilibili cv11808878，2021）。
    # 符号从炮的**功能性**出发，并严格区分炸实 / 炸虚：
    #   H 炸实拦截（hurt）  D 炸虚拦截
    #   B 炸实分离          b 炸虚分离
    #   S 炸实热过渡        s 炸虚热过渡   （separate，专打冰车/矿工/跳跳）
    #
    # **和其它方言互斥的一点**：这里 ``S`` 是热过渡炮，而读本/白菜方言里
    # ``S`` 是同步炮。原文明写「取消 S 作为同步炮的含义，多个炮同时生效
    # 则直接复写 P」。所以 PHP 只能作为独立方言，不能并进默认表。
    #
    # 作者自称「纯粹胡诌，不建议当真」，是个人提案而非社区标准；但确实用在
    # 实战阵解里（wiki 阵型:de_二十炮 的阵解作者即渐强）。
    "php": {
        "H": SymbolInfo(KIND_COB, "intercept_hurt", 1, 1),
        "h": SymbolInfo(KIND_COB, "intercept_hurt_back", 1, 1),
        "D": SymbolInfo(KIND_COB, "intercept_virtual", 1, 1),
        "d": SymbolInfo(KIND_COB, "intercept_virtual_back", 1, 1),
        "B": SymbolInfo(KIND_COB, "separate_hurt", 1, 1),
        "b": SymbolInfo(KIND_COB, "separate_virtual", 1, 1),
        "S": SymbolInfo(KIND_COB, "transition_hurt", 1, 1),
        "s": SymbolInfo(KIND_COB, "transition_virtual", 1, 1),
        "a": SymbolInfo(KIND_ASH, "squash", 1, 1),
        "C": SymbolInfo(KIND_FODDER, "hard", 1, 0),
        "c": SymbolInfo(KIND_FODDER, "soft", 1, 0),
    },
}

# Longest-match-first token regex. Order matters: PP before P, I3 before I, A' before A.
#
# Three tolerances beyond the plain table:
#   * ``Ice3`` / ``ICE-3`` / ``ICE2`` -- ice written out instead of ``I3``/``I2``;
#   * a run of apostrophes (``P''``, ``d''``) -- 撇号可以叠，表示第二个替代变体;
#   * a digit index on a cob (``B1``, ``PSD2``) -- docs/track-format.md §3 文法里
#     写了「符号 ["'"] [数字后缀]」，指第几门炮。``I1``..``I4`` 是冰的编号，不是
#     下标，所以数字下标只对炮类符号生效；又因为炮的编号是 1 基，下标只收
#     ``[1-9]``——否则 ``PP0`` 里那个 ``0`` 会被吞掉，而 ``0`` 在语料里是个
#     由阵解自行声明的局部符号（见 shorthand.parse_shorthand 的 local_symbols）。
SYMBOL_RE = re.compile(
    r"(?:[Ii][Cc][Ee]-?[0-4]?|IO|PP|SS|BB|DD|I[1-4]|[PpSsBbDdAaJWNnICcHh])'*"
    r"(?:(?<=[PpSsBbDdHh])[1-9]\d*|(?<=[PpSsBbDdHh]')[1-9]\d*)?"
)

#: Placeholder for a symbol no table defines.  ``al=0`` so a kept-unknown never
#: fakes a refresh (see :data:`ast.KIND_UNKNOWN`).
UNKNOWN_INFO = SymbolInfo(KIND_UNKNOWN, None, 1, 0)

_KINDS = {
    "cob": KIND_COB, "ash": KIND_ASH, "doom": KIND_DOOM, "ice": KIND_ICE,
    "fodder": KIND_FODDER, "natural": KIND_NATURAL, "none": KIND_UNKNOWN,
}


def parse_local_symbols(spec: str) -> Dict[str, SymbolInfo]:
    """Parse a per-track symbol declaration into an ``extra`` mapping.

    轨道读本 §2.5.1: 「大写字母表达常规操作,**小写字母表达非常规操作
    (具体阵型具体解释)**」 -- a symbol's meaning can be local to one 阵解, so a
    track may declare its own.  Format is comma separated ``sym=kind`` with
    optional ``:variant`` / ``*count`` / ``@al``::

        "n=doom:back, s=cob:sync_back, H=cob:delay@1, 0=none@0"

    Later entries win.  Raises ``ValueError`` on an unknown kind.
    """
    out: Dict[str, SymbolInfo] = {}
    for item in spec.split(","):
        item = item.strip()
        if not item:
            continue
        if "=" not in item:
            raise ValueError(f"local symbol {item!r}: expected 'sym=kind'")
        sym, rhs = (x.strip() for x in item.split("=", 1))
        if not sym:
            raise ValueError(f"local symbol {item!r}: empty symbol")
        al: Optional[int] = None
        count = 1
        if "@" in rhs:
            rhs, al_s = rhs.rsplit("@", 1)
            al = int(al_s)
        if "*" in rhs:
            rhs, cnt_s = rhs.rsplit("*", 1)
            count = int(cnt_s)
        kind_s, _, variant = rhs.strip().partition(":")
        kind_s = kind_s.strip().lower()
        if kind_s not in _KINDS:
            raise ValueError(
                f"local symbol {sym!r}: unknown kind {kind_s!r}; "
                f"expected one of {sorted(_KINDS)}")
        kind = _KINDS[kind_s]
        if al is None:
            al = {KIND_COB: 1, KIND_ASH: 1, KIND_DOOM: 2,
                  KIND_NATURAL: 1}.get(kind, 0)
        out[sym] = SymbolInfo(kind, variant.strip() or None, count, al)
    return out


def _symbol_re(extra: Optional[Mapping[str, "SymbolInfo"]]) -> "re.Pattern[str]":
    """``SYMBOL_RE`` widened with locally declared symbols (longest first)."""
    if not extra:
        return SYMBOL_RE
    alts = sorted((re.escape(k) for k in extra), key=len, reverse=True)
    return re.compile("|".join(alts) + "|" + SYMBOL_RE.pattern)


#: ``Ice3`` / ``ICE-3`` / ``ice2`` -> ``I3`` / ``I3`` / ``I2``；不带数字 -> ``I``
_ICE_SPELLED = re.compile(r"^[Ii][Cc][Ee]-?([0-4])?$")


def split_symbol(symbol: str) -> Tuple[str, int, Optional[int]]:
    """``"P''3"`` -> ``("P", 2, 3)``: (基础符号, 撇号个数, 数字下标)。"""
    m = re.match(r"^(.*?)('*)(\d*)$", symbol, re.S)
    base, primes, idx = m.group(1), m.group(2), m.group(3)
    if not base:                                   # 形如 "I3"：数字属于符号本身
        base, primes, idx = symbol, "", ""
    return base, len(primes), int(idx) if idx else None


def lookup(
    symbol: str,
    dialect: str = DEFAULT_DIALECT,
    extra: Optional[Mapping[str, SymbolInfo]] = None,
) -> SymbolInfo:
    """Resolve one symbol.  ``extra`` (a per-track declaration) wins over the
    dialect table, which wins over the base table.

    Tolerates the spelled-out ice forms, a doubled apostrophe (second alternate
    variant) and a cob's digit index -- all of which appear in the corpus but
    would blow up an exact table lookup.
    """
    if dialect not in DIALECTS:
        raise ValueError(f"unknown dialect {dialect!r}; expected one of {DIALECTS}")
    if extra and symbol in extra:
        return extra[symbol]
    info = _DIALECT[dialect].get(symbol) or _BASE.get(symbol)
    if info is not None:
        return info

    ice = _ICE_SPELLED.match(symbol)
    if ice:
        return _BASE["I" + ice.group(1)] if ice.group(1) else _BASE["I"]

    base, primes, _idx = split_symbol(symbol)
    if primes:
        # P'' -> 查 P'，variant 记为 "<variant>_2"；再找不到就退回无撇号的 P
        one = _DIALECT[dialect].get(base + "'") or _BASE.get(base + "'")
        plain = _DIALECT[dialect].get(base) or _BASE.get(base)
        src = one or plain
        if src is not None:
            v = src.variant
            if primes >= 2:
                v = f"{v}_{primes}" if v else f"alt{primes}"
            return SymbolInfo(src.kind, v, src.count, src.al_each)
    if _idx is not None:
        plain = _DIALECT[dialect].get(base) or _BASE.get(base)
        if plain is not None:
            return plain
    raise ValueError(f"unknown operation symbol {symbol!r}")


def tokenize_ops(
    text: str,
    dialect: str = DEFAULT_DIALECT,
    extra: Optional[Mapping[str, SymbolInfo]] = None,
    keep_unknown: bool = False,
) -> Tuple[Tuple[str, SymbolInfo], ...]:
    """Split an operation string like ``"IP-PP"`` *without* logic symbols
    (caller splits on ``| - /`` first) into ``((symbol, info), ...)``.

    Raises ValueError on any character that is not a known symbol.
    """
    out = []
    pos = 0
    s = text.strip()
    rx = _symbol_re(extra)
    while pos < len(s):
        if s[pos].isspace():
            pos += 1
            continue
        m = rx.match(s, pos)
        if not m:
            if keep_unknown:
                # One character, kind=unknown, al=0 -- keeps the rest of the
                # wave parseable instead of losing the whole track.
                out.append((s[pos], UNKNOWN_INFO))
                pos += 1
                continue
            raise ValueError(f"unexpected character {s[pos]!r} at {pos} in {text!r}")
        sym = m.group(0)
        try:
            info = lookup(sym, dialect, extra)
        except ValueError:
            # 正则认得、当前方言不认得（如 duben 下的 H —— 它是 php 方言的
            # 符号）。keep_unknown 必须在这里也兜住，否则「匹配得上但查不到」
            # 会绕过占位分支直接抛出去。
            if not keep_unknown:
                raise
            info = UNKNOWN_INFO
        out.append((sym, info))
        pos = m.end()
    return tuple(out)
