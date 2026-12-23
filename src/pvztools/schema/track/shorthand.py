"""速记 (shorthand) track parser and dumper (docs/track-format.md §3).

Grammar (§3)::

    [节奏名 ':'] 波串 [波长列表]
    波串     := 波 ('|' 波)*
    波       := 半场 ['/' 半场]
    半场     := 操作串 ['-' 操作串]
    操作串   := 操作*
    波长列表 := '(' 数值 (分隔 数值)* ')' | 数值 (分隔 数值)*

Implemented here:

* §3.1 复写/简写 detection (``mirrored`` flag, pure-简写 split by al);
* §3.1b tolerance rules (fullwidth punctuation, ``+`` for ``-``, stray
  ``|``, length qualifiers, ``Ice3``/``I0``/``io``, annotation stripping,
  case-insensitive rhythm names, ``wN:`` per-wave prefix mode, backtick /
  ``’`` / ``₁`` as ``'``);
* §2.3 per-item length unit inference via :func:`timing.seconds_or_cs`.

Every normalisation is recorded in ``Track.meta["normalized_from"]``;
dropped annotations go to ``meta["annotations"]`` plus a warning with code
``ANNOTATION_DROPPED`` in ``meta["warnings"]``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

from ..timing import seconds_or_cs
from .ast import (
    KIND_ICE,
    KIND_UNKNOWN,
    Target,
    PHASE_POST,
    PHASE_PRE,
    HalfWave,
    Op,
    RhythmName,
    Track,
    Wave,
    KIND_COB,
    KIND_ASH,
    KIND_DOOM,
)
from .rhythm import looks_like_rhythm_name, parse_rhythm_name
from .symbols import (
    DEFAULT_DIALECT,
    DIALECTS,
    SymbolInfo,
    parse_local_symbols,
    tokenize_ops,
)

__all__ = ["parse_shorthand", "dump_shorthand", "ShorthandError"]


class ShorthandError(ValueError):
    """Parse error with a machine-readable ``code`` (§3.1b / §6)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


# --- §3.1b text normalisation ---------------------------------------------
_FULLWIDTH = {
    "：": ":",
    "（": "(",
    "）": ")",
    "｜": "|",
    "，": ",",
    "、": ",",
    "～": "~",
    "＋": "+",
    "－": "-",
    "／": "/",
    "　": " ",
}
_APOSTROPHES = {"`": "'", "’": "'", "‘": "'", "′": "'", "₁": "'"}

# ``wN:`` may follow whitespace or a ``|`` ("w1:PP|w2:I-PP")
_WAVE_PREFIX_RE = re.compile(r"(?:^|[\s|])w(\d+)\s*:", re.IGNORECASE)
_PAREN_RE = re.compile(r"\(([^()]*)\)")
# 内联落点 "(行-列)"：N(5-8) = 5 路 8 列。字符类和波长表重叠（都是数字加 '-'），
# 所以必须在波长分支之前判掉，否则会被读成波长 "5-8" 而报 LENGTH_SYNTAX。
_INLINE_TARGET_RE = re.compile(r"\(\s*([1-6])\s*-\s*(\d{1,2}(?:\.\d+)?)\s*\)")
# A parenthesised length list: digits plus separators / qualifiers only.
_LENGTH_LIST_RE = re.compile(r"^[\d.,|/~+\-×xXsS秒\s连续冰波]*\d[\d.,|/~+\-×xXsS秒\s连续冰波]*$")
# Bare tail: "...ops 1976|1976|750|749" / "...ops 6|6|6|9|9" / "...ops 12s"
# 操作串与尾随波长表之间的分隔可以是空白、逗号，也可以是 ``|``
# （``I-PPP|I-PPP|PPP|15 15 6``）——波永远不以数字开头，所以不会误切。
_BARE_TAIL_RE = re.compile(
    r"^(?P<ops>.*?[^\s,|])[\s,|]+(?P<lens>\d[\d.,|/~+\-×xXsS秒\s连续冰波]*)$")
_LENGTH_ITEM_RE = re.compile(
    r"^(?P<a>\d+(?:\.\d+)?)(?:~(?P<b>\d+(?:\.\d+)?))?\s*(?P<unit>[sS秒])?\s*(?P<hint>[+\-])?"
    r"\s*(?:[×xX](?P<mult>\d+))?(?P<junk>.*)$"
)
_ICE_VARIANT_RE = re.compile(r"I(?:ce)?([0-4])", re.IGNORECASE)


def _normalize_text(text: str, notes: List[str]) -> str:
    """Apply the character-level rules of §3.1b and record them in ``notes``."""
    out = []
    seen_full = False
    seen_apos = False
    for ch in text:
        if ch in _FULLWIDTH:
            out.append(_FULLWIDTH[ch])
            seen_full = True
        elif ch in _APOSTROPHES:
            out.append("'")
            seen_apos = True
        elif ch in "\r\n\t":
            out.append(" ")
        else:
            out.append(ch)
    if seen_full:
        notes.append("fullwidth punctuation -> ASCII")
    if seen_apos:
        notes.append("backtick/’/₁ -> '")
    return "".join(out)


#: ``ICE-3`` / ``ICE2`` / ``Ice3`` -> ``I3`` / ``I2`` / ``I3``。
#: 必须在按 ``-`` 切相位**之前**做：``ICE-3`` 里的 ``-`` 会被当成过渡符切开，
#: 词法层再也看不到完整符号。
_ICE_SPELLED_RE = re.compile(
    r"(?<![A-Za-z0-9])[Ii][Cc][Ee](?:-?([0-4])|(?![A-Za-z0-9]))")

#: 「操作行数」串：每个有落点的操作一位数字，行号只可能是 1..6。
#: 与波长表的区分靠三点：不含任何分隔符、长度 >= 5、每一位都落在 1..6。
#: ``1738``（波长）里有 7 和 8，``1150`` 里有 0，都不会被误判。
_ROWS_RE = re.compile(r"[1-6]{5,}")
#: 「时机」串：``240,240,359/241,+264``——逗号分操作、``/`` 分上下半场、
#: ``+N`` 表示相对上一个操作。
_TIMES_RE = re.compile(r"[+-]?\d{1,4}(?:\s*[,，]\s*[+-]?\d{1,4})*"
                       r"(?:\s*/\s*[+-]?\d{1,4}(?:\s*[,，]\s*[+-]?\d{1,4})*)?")

#: ``[PP]`` —— 方括号出现在操作串里（``IPP-B-[PP]DD``、``NDD[DD]``），
#: 含义原帖未说明；剥掉括号保住里面的操作，比整条解析失败强。
_BRACKET_RE = re.compile(r"[\[\]]")
#: ``PP~`` / ``A₁Aa~PP`` —— 波动符，原文注「~ 表示可能意外刷新可能不刷」。
#: 它标注的是不确定性而不是操作，去掉后其余部分照常成立。
_TILDE_IN_OPS_RE = re.compile(r"(?<=[A-Za-z'])~(?=[A-Za-z|]|$)")


def _split_rhythm(text: str) -> Tuple[Optional[str], str]:
    """Split ``"P6: PP|PP"`` / ``"邻C6u I-PP|..."`` into (name, rest).

    The left part is taken as a rhythm name only when it looks like one
    (§3.1b "节奏名小写 / 带前缀"): short, no ``|``, family letter + digit.
    """
    if ":" in text:
        left, right = text.split(":", 1)
        if looks_like_rhythm_name(left):
            return left.strip(), right.strip()
    parts = text.split(None, 1)
    if len(parts) == 2:
        rest = parts[1].strip()
        # "I3PP 1976" / "I3PP (1976, 1836)" are op strings with a length list
        # tacked on, not a rhythm name followed by a body.
        core = rest[1:-1].strip() if rest.startswith("(") and rest.endswith(")") else rest
        if (
            looks_like_rhythm_name(parts[0])
            and not _WAVE_PREFIX_RE.search(text)
            and not _LENGTH_LIST_RE.match(core)
        ):
            return parts[0], rest
    return None, text.strip()


# --- lengths ----------------------------------------------------------------
def _parse_length_item(item: str) -> Tuple[Optional[int], Optional[Tuple[int, int]], Optional[str], int]:
    """Parse one length item (§2.3 + §3.1b qualifiers).

    Returns ``(length_cs, length_range, hint, multiplicity)``. Unit is
    inferred per item (``<=100`` seconds, else cs) unless an explicit
    ``s``/``秒`` suffix is present.
    """
    item = item.strip()
    if item.startswith("~"):
        # ``(~1400×3)`` —— 前导 ~ 是「约」，不是范围符（范围写作 ``539~619``）
        item = item[1:].lstrip()
    m = _LENGTH_ITEM_RE.match(item)
    if not m:
        raise ShorthandError("LENGTH_SYNTAX", f"cannot parse wave length {item!r}")
    junk = m.group("junk").strip()
    if junk and not re.fullmatch(r"[连续冰波\s]*", junk):
        raise ShorthandError("LENGTH_SYNTAX", f"unexpected {junk!r} in wave length {item!r}")

    def to_cs(v: str) -> int:
        if m.group("unit"):
            return int(round(float(v) * 100))
        return seconds_or_cs(float(v))

    a = to_cs(m.group("a"))
    mult = int(m.group("mult")) if m.group("mult") else 1
    if m.group("b"):
        return None, (a, to_cs(m.group("b"))), m.group("hint"), mult
    return a, None, m.group("hint"), mult


def _parse_length_list(text: str, notes: List[str]) -> List[Tuple[Optional[int], Optional[Tuple[int, int]], Optional[str]]]:
    items = [s for s in re.split(r"[,|/\s]+", text.strip()) if s != ""]
    if len(items) != len(re.split(r"[,|/\s]+", text.strip())):
        notes.append("empty length slot ignored")
    out = []
    for item in items:
        cs, rng, hint, mult = _parse_length_item(item)
        if mult != 1:
            notes.append(f"length {item!r} expanded x{mult}")
        if hint:
            notes.append(f"length qualifier {hint!r} on {item!r} kept as length_hint")
        out.extend([(cs, rng, hint)] * mult)
    return out


# --- operations ---------------------------------------------------------------
def _normalize_ops_text(text: str, notes: List[str]) -> str:
    """Symbol-level aliases: ``Ice3``→``I3``, ``io``→``IO``, ``+``→``-``."""
    s = text
    if "+" in s:
        s = s.replace("+", "-")
        notes.append("'+' -> '-'")
    s2 = re.sub(r"[Ii]ce([0-4])", r"I\1", s)
    if s2 != s:
        notes.append("Ice<n> -> I<n>")
        s = s2
    s2 = s.replace("io", "IO")  # §3.1b: ``io`` == ``IO``, also glued to other symbols ("ioPP")
    if s2 != s:
        notes.append("io -> IO")
        s = s2
    return s


@dataclass(frozen=True)
class _Ctx:
    """Everything the tokeniser needs beyond the text itself.

    Bundled because ``extra`` / ``keep_unknown`` have to reach the same place
    ``dialect`` already does, six helpers deep.
    """

    dialect: str = DEFAULT_DIALECT
    extra: Optional[Mapping[str, SymbolInfo]] = None
    keep_unknown: bool = False


def _tokenize_segment(text: str, ctx: "_Ctx", phase: str) -> List[Op]:
    """Tokenise one '-'-free, '/'-free operation string into ``Op`` objects.

    Two things are cut out here because they are not symbols:
    ``I0`` (§3.1b, variant ``ice0``) and an inline landing spot ``(行-列)``,
    which attaches to the op just before it (``N(5-8)`` = 核 at 5 路 8 列).
    Everything else goes through :func:`symbols.tokenize_ops`.
    """
    ops: List[Op] = []
    pos = 0
    for m in re.finditer("I0|" + _INLINE_TARGET_RE.pattern, text):
        ops.extend(_tokenize_plain(text[pos : m.start()], ctx, phase))
        if m.group(0) == "I0":
            ops.append(Op(symbol="I0", kind=KIND_ICE, variant="ice0",
                          count=1, al=0, phase=phase))
        elif ops:
            ops[-1] = replace(ops[-1], target=Target(rows=(int(m.group(1)),),
                                                     col=float(m.group(2))))
        pos = m.end()
    ops.extend(_tokenize_plain(text[pos:], ctx, phase))
    return ops


def _tokenize_plain(text: str, ctx: "_Ctx", phase: str) -> List[Op]:
    if not text.strip():
        return []
    try:
        toks = tokenize_ops(text, ctx.dialect, ctx.extra, ctx.keep_unknown)
    except ValueError as exc:
        raise ShorthandError("UNKNOWN_SYMBOL", f"{exc}") from None
    return [
        Op(symbol=sym, kind=info.kind, variant=info.variant, count=info.count,
           al=info.al_each * info.count, phase=phase)
        for sym, info in toks
    ]


def _split_top(text: str, sep: str) -> List[str]:
    """Split on ``sep`` but never inside parentheses.

    Needed because an inline landing spot is written ``N(5-7)`` -- the ``-``
    and ``/`` that separate 过渡 / 半场 also occur *inside* that group, and a
    naive ``str.split`` tears it in half.
    """
    out, buf, depth = [], [], 0
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            out.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    out.append("".join(buf))
    return out


def _parse_half(text: str, ctx: "_Ctx") -> HalfWave:
    """半场 := 操作串 ['-' 操作串]. With several ``-`` (``BI-c-c-PPD``) the
    first segment is ``pre`` and everything after the first ``-`` is
    ``post`` — the refresh-triggering op always follows the first ``-``."""
    segs = _split_top(text, "-")
    if len(segs) == 1:
        return HalfWave(tuple(_tokenize_segment(segs[0], ctx, PHASE_POST)))
    ops = _tokenize_segment(segs[0], ctx, PHASE_PRE)
    for seg in segs[1:]:
        ops.extend(_tokenize_segment(seg, ctx, PHASE_POST))
    return HalfWave(tuple(ops))


def _wave_al(wave: Wave) -> int:
    return sum(op.al for op in wave.top.ops)


def _parse_wave(text: str, selector: Tuple[int, ...], ctx: "_Ctx",
                notes: Optional[List[str]] = None) -> Wave:
    raw = text.strip()
    halves = _split_top(raw, "/")
    if len(halves) > 2:
        wave = _parse_wave_per_phase(raw, selector, ctx, notes)
        if wave is not None:
            return wave
        raise ShorthandError("WAVE_SYNTAX", f"more than one '/' in wave {raw!r}")
    if len(halves) == 2:
        top_s, bot_s = halves
        top = _parse_half(top_s, ctx)
        bottom: Optional[HalfWave] = _parse_half(bot_s, ctx)
    else:
        top = _parse_half(raw, ctx)
        bottom = None
    wave = Wave(selector=selector, top=top, bottom=bottom, raw=raw)
    # §3.1 rule 1: al < 2 and no '/' -> simplified, mirror to the other half
    mirrored = bottom is None and _wave_al(wave) < 2
    return replace(wave, mirrored=mirrored)


#: 会落点的操作类型——垫材与冰不占「操作行数」的位置
_TARGETABLE = (KIND_COB, KIND_ASH, KIND_DOOM)


def _apply_rows_and_times(wave: Wave, rows: str, times: Optional[str],
                          warnings: List[Dict[str, Any]]) -> Wave:
    """把「操作行数(及时机)」按顺序贴到本波有落点的操作上。

    顺序是先上半场再下半场；``C``（垫材）与 ``I``（冰）不占位——这是从
    ``PPSSDA-C(242414)``（7 个操作、6 位数字）与 ``IPP-NHH,1150(24224)``
    （含 I 共 6 个、5 位数字）反推出来的，13 个波次全部自洽。
    """
    halves = [h for h in (wave.top, wave.bottom) if h is not None]
    # 每**门炮**一位数字，不是每个操作：``PP`` 是一个符号两门炮，吃两位。
    # 这也正是 Target.rows 是元组的原因（§4「PP、DD 按顺序配对多行落点」）。
    idxs = [(hi, oi, o.count) for hi, h in enumerate(halves)
            for oi, o in enumerate(h.ops) if o.kind in _TARGETABLE]
    need = sum(c for _, _, c in idxs)
    if need != len(rows):
        warnings.append({"code": "ROWS_COUNT",
                         "message": f"{len(rows)} rows for {need} cobs"})
        return wave
    tlist: List[List[str]] = []
    if times:
        parts = times.split("/")
        tlist = [[x.strip() for x in p.replace("，", ",").split(",") if x.strip()]
                 for p in parts]
        if sum(len(x) for x in tlist) != need:
            warnings.append({"code": "TIMES_COUNT",
                             "message": f"{sum(len(x) for x in tlist)} times for {need} cobs"})
            tlist = []
    flat_times = [t for part in tlist for t in part] if tlist else []

    new_halves: List[List[Op]] = [list(h.ops) for h in halves]
    n = 0
    for hi, oi, cnt in idxs:
        op = new_halves[hi][oi]
        upd: Dict[str, Any] = {}
        if op.target is None:
            upd["target"] = Target(rows=tuple(int(d) for d in rows[n : n + cnt]), col=9.0)
        if flat_times:
            got = flat_times[n : n + cnt]
            if len({t.lstrip("+") for t in got}) > 1:
                warnings.append({"code": "TIMES_SPLIT",
                                 "message": f"{op.symbol} spans differing times {got}; first kept"})
            upd["effect_cs"] = int(got[0])
            upd["relative"] = got[0].startswith("+")
        if upd:
            new_halves[hi][oi] = replace(op, **upd)
        n += cnt
    top = HalfWave(tuple(new_halves[0]))
    bottom = HalfWave(tuple(new_halves[1])) if len(new_halves) > 1 else None
    return replace(wave, top=top, bottom=bottom)


def _parse_wave_per_phase(raw: str, selector: Tuple[int, ...], ctx: "_Ctx",
                          notes: Optional[List[str]]) -> Optional[Wave]:
    """每个过渡段各带上下半场的波：``Ia/P-c-Pd/PD``。

    普通写法一波只有一个 ``/``。但过渡段多的时候，``-`` 切出来的每一段都可能
    自带 ``/``。这里先按 ``-`` 切相位、再在段内切 ``/``；没有 ``/`` 的段（多是
    垫材过渡）归到上半场并记一笔——原文没说它算哪半场，不猜。

    返回 ``None`` 表示这不是这种结构（交回调用方按原来的错误处理）。
    """
    segs = _split_top(raw, "-")
    if not any(len(_split_top(sg, "/")) == 2 for sg in segs):
        return None
    if any(len(_split_top(sg, "/")) > 2 for sg in segs):
        return None
    top_ops: List[Op] = []
    bot_ops: List[Op] = []
    unsplit = False
    for i, seg in enumerate(segs):
        phase = PHASE_PRE if i == 0 else PHASE_POST
        parts = _split_top(seg, "/")
        if len(parts) == 2:
            top_ops.extend(_tokenize_segment(parts[0], ctx, phase))
            bot_ops.extend(_tokenize_segment(parts[1], ctx, phase))
        else:
            top_ops.extend(_tokenize_segment(seg, ctx, phase))
            unsplit = unsplit or bool(seg.strip())
    if unsplit and notes is not None:
        notes.append("segments without '/' placed in the upper half")
    return Wave(selector=selector, top=HalfWave(tuple(top_ops)),
                bottom=HalfWave(tuple(bot_ops)), raw=raw, mirrored=False)


def _split_simplified(text: str, ctx: "_Ctx") -> List[str]:
    """§3.1 rule 2: pure 简写 串 (no ``| - /``) — a wave closes as soon as the
    accumulated al reaches 1 (P/A = 1, N = 2, I/C = 0): ``PIPIPN`` →
    ``P|IP|IP|N``. Leftover ops that never reach 1 al are an error."""
    ops = _tokenize_segment(text, ctx, PHASE_POST)
    waves: List[str] = []
    cur: List[str] = []
    acc = 0
    for op in ops:
        cur.append(op.symbol)
        acc += op.al
        if acc >= 1:
            waves.append("".join(cur))
            cur = []
            acc = 0
    if cur:
        raise ShorthandError(
            "SIMPLIFIED_AMBIGUOUS",
            f"trailing {''.join(cur)!r} in {text!r} does not complete a wave (al < 1)",
        )
    return waves


# --- public API -----------------------------------------------------------------
def parse_shorthand(
    text: str,
    dialect: str = DEFAULT_DIALECT,
    local_symbols: Optional[Union[str, Mapping[str, SymbolInfo]]] = None,
    keep_unknown: bool = False,
) -> Track:
    """Parse one shorthand line (§3) into ``Track(kind="shorthand")``.

    ``local_symbols`` declares symbols that only this 阵解 uses -- either a
    spec string for :func:`symbols.parse_local_symbols` (``"s=cob:sync_back"``)
    or a ready mapping.  轨道读本 §2.5.1 makes this necessary: lowercase
    letters are 非常规操作 "具体阵型具体解释", so `s` / `H` / `0` mean whatever
    their author said they mean and must not be baked into the global table.

    ``keep_unknown=True`` turns an unresolvable symbol into
    ``kind=KIND_UNKNOWN, al=0`` plus an ``UNKNOWN_SYMBOL`` warning instead of
    raising, so one strange letter does not cost the whole track.

    Raises :class:`ShorthandError` (a ``ValueError``) with ``code`` in
    ``UNKNOWN_SYMBOL``, ``SIMPLIFIED_AMBIGUOUS``, ``WAVE_SYNTAX``,
    ``LENGTH_SYNTAX``, ``EMPTY``.
    """
    if dialect not in DIALECTS:
        raise ValueError(f"unknown dialect {dialect!r}; expected one of {DIALECTS}")
    extra = (parse_local_symbols(local_symbols)
             if isinstance(local_symbols, str) else local_symbols)
    ctx = _Ctx(dialect, extra, keep_unknown)
    notes: List[str] = []
    warnings: List[Dict[str, Any]] = []
    annotations: List[str] = []

    s = _normalize_text(text, notes).strip()
    if _ICE_SPELLED_RE.search(s):
        s = _ICE_SPELLED_RE.sub(lambda m: "I" + (m.group(1) or ""), s)
        notes.append("ICE/Ice3/ICE-3 -> I/I3")
    # trailing sentence punctuation ("...(1308|1308|1308)。")
    s2 = s.rstrip("。.;；,")
    if s2 != s:
        notes.append("trailing punctuation dropped")
        s = s2.strip()
    if not s:
        raise ShorthandError("EMPTY", "empty shorthand")

    name, body = _split_rhythm(s)
    rhythm: Optional[RhythmName] = parse_rhythm_name(name) if name else None

    # parentheses: the last numeric group is the length list, others are annotations
    rows_text: Optional[str] = None
    times_text: Optional[str] = None
    length_text: Optional[str] = None
    tail_after_lengths = ""
    pieces: List[str] = []
    pos = 0
    for m in _PAREN_RE.finditer(body):
        inner = m.group(1)
        if (_INLINE_TARGET_RE.fullmatch(m.group(0))
                and m.start() > 0 and (body[m.start() - 1].isalnum()
                                       or body[m.start() - 1] == "'")):
            # 紧跟在符号后面的 "(行-列)" 是落点，原样留给分词器
            pieces.append(body[pos : m.end()])
            pos = m.end()
            continue
        if _ROWS_RE.fullmatch(inner.strip()) and rows_text is None:
            # wiki 原文：「下文轨道后若存在括弧，则内容依次表示操作行数及时机」
            rows_text = inner.strip()
            pieces.append(body[pos : m.start()])
            pos = m.end()
            continue
        if rows_text is not None and times_text is None and _TIMES_RE.fullmatch(inner.strip()):
            times_text = inner.strip()
            pieces.append(body[pos : m.start()])
            pos = m.end()
            continue
        if _LENGTH_LIST_RE.match(inner.strip()):
            if length_text is not None:
                warnings.append({"code": "ANNOTATION_DROPPED", "message": f"extra length list ({length_text}) ignored"})
            pieces.append(body[pos : m.start()])
            length_text = inner
            pos = m.end()
            tail_after_lengths = body[pos:]
        else:
            annotations.append(inner.strip())
            warnings.append({"code": "ANNOTATION_DROPPED", "message": f"annotation ({inner.strip()}) dropped"})
            pieces.append(body[pos : m.start()])
            pos = m.end()
    if length_text is None:
        pieces.append(body[pos:])
        ops_text = "".join(pieces)
    else:
        ops_text = "".join(pieces)
        tail = tail_after_lengths.strip(" ,;")
        if tail:
            annotations.append(tail)
            warnings.append({"code": "ANNOTATION_DROPPED", "message": f"trailing text {tail!r} after length list dropped"})
    if annotations:
        notes.append("annotations stripped")
    ops_text = ops_text.strip().strip(",").strip()
    if _BRACKET_RE.search(ops_text):
        ops_text = _BRACKET_RE.sub("", ops_text)
        notes.append("brackets stripped from ops")
    if _TILDE_IN_OPS_RE.search(ops_text):
        ops_text = _TILDE_IN_OPS_RE.sub("", ops_text)
        notes.append("'~' (可能刷新可能不刷) dropped from ops")

    if length_text is None:
        m = _BARE_TAIL_RE.match(ops_text)
        if m:
            ops_text = m.group("ops")
            length_text = m.group("lens")
            notes.append("bare-tail length list")

    ops_text = _normalize_ops_text(ops_text, notes)

    # --- waves
    # 分波符方言：没有 '|' 时，逗号或 **两个以上** 斜杠也当分波符。
    # 一波最多两个半场，所以 ``BBPP/BBPP/BBPP/BBPP`` 的斜杠不可能是分场符；
    # 单个斜杠仍按分场符处理（``PD/PSSS``）。``wN:`` 逐波模式下每个波各自
    # 带半场（``w1:PSD/PDD w19:PSD/PSD``），那里的斜杠一律是分场符，排除掉。
    if "|" not in ops_text and not _WAVE_PREFIX_RE.search(ops_text):
        if ops_text.count(",") >= 2:
            ops_text = ops_text.replace(",", "|")
            notes.append("',' read as wave separator")
        elif len(_split_top(ops_text, "/")) > 2:
            ops_text = "|".join(_split_top(ops_text, "/"))
            notes.append("'/' read as wave separator")

    waves: List[Wave] = []
    prefix_hits = list(_WAVE_PREFIX_RE.finditer(ops_text))
    if prefix_hits:
        # §3.1b 'wN:' per-wave mode: selector = N
        notes.append("wN: per-wave prefix mode")
        for i, hit in enumerate(prefix_hits):
            end = prefix_hits[i + 1].start() if i + 1 < len(prefix_hits) else len(ops_text)
            chunk = ops_text[hit.end() : end].strip()
            n = int(hit.group(1))
            parts = [p for p in chunk.split("|") if p.strip()]
            if len(parts) > 1:
                warnings.append({"code": "WAVE_PREFIX_MULTI", "message": f"w{n}: contains '|'; all parts get selector ({n},)"})
            for part in parts:
                waves.append(_parse_wave(part, (n,), ctx, notes))
    else:
        if "|" in ops_text:
            parts = ops_text.split("|")
            # 首尾的空段只是书写习惯——社区普遍把轨道写成 ``|PPDD|PP|``，两端
            # 各多一根竖线。但**中间**的空段是有意义的**空波**：例如 S6
            # ``|PD/P|P/PD||PD/P|P/PD|IPP-PP|`` 的第 3 波不做任何操作。把它一
            # 起丢掉会让 6 波循环变成 5 波，之后每一波都提前一波生效。
            stripped = False
            while parts and not parts[0].strip():
                parts.pop(0)
                stripped = True
            while parts and not parts[-1].strip():
                parts.pop()
                stripped = True
            if stripped:
                notes.append("empty waves from stray '|' dropped")
            if any(not p.strip() for p in parts):
                notes.append("interior empty waves kept")
        elif "-" in ops_text or "/" in ops_text:
            parts = [ops_text]  # §3.1 rule 3: single wave
        else:
            parts = _split_simplified(ops_text, ctx)  # §3.1 rule 2
            if len(parts) > 1:
                notes.append("pure 简写 split by accumulated al")
        for i, part in enumerate(parts, 1):
            waves.append(_parse_wave(part, (i,), ctx, notes))
    if not waves:
        raise ShorthandError("EMPTY", f"no waves in {text!r}")

    # --- lengths
    hints: List[Optional[str]] = [None] * len(waves)
    if length_text is not None:
        items = _parse_length_list(length_text, notes)
        if len(items) != len(waves):
            warnings.append({
                "code": "LENGTH_COUNT_MISMATCH",
                "message": f"{len(items)} lengths for {len(waves)} waves",
            })
        for i, (cs, rng, hint) in enumerate(items[: len(waves)]):
            waves[i] = replace(waves[i], length_cs=cs, length_range=rng)
            hints[i] = hint

    # --- 操作行数 / 时机（wiki 逐波写法）
    if rows_text is not None:
        if len(waves) != 1:
            warnings.append({"code": "ROWS_MULTI_WAVE",
                             "message": "rows string only applies to a single wave"})
        else:
            waves[0] = _apply_rows_and_times(waves[0], rows_text, times_text, warnings)
            notes.append("rows (and times) applied to ops")

    # keep_unknown must not be silent: surface what was not understood
    # A symbol the caller explicitly declared as ``none`` is a decision, not a
    # failure -- only warn about what nothing resolved.
    unresolved = sorted({op.symbol for w in waves
                         for half in (w.top, w.bottom) if half is not None
                         for op in half.ops
                         if op.kind == KIND_UNKNOWN and not (extra and op.symbol in extra)})
    if unresolved:
        warnings.append({
            "code": "UNKNOWN_SYMBOL",
            "message": "kept as al=0 placeholders: " + " ".join(unresolved),
        })

    meta: Dict[str, Any] = {
        "raw": text,
        "normalized_from": notes,
        "annotations": annotations,
        "warnings": warnings,
        "length_hint": hints,
        "local_symbols": sorted(extra) if extra else [],
    }
    return Track(waves=tuple(waves), rhythm=rhythm, dialect=dialect, kind="shorthand", meta=meta)


def _dump_half(half: HalfWave) -> str:
    pre = "".join(op.symbol for op in half.ops if op.phase == PHASE_PRE)
    post = "".join(op.symbol for op in half.ops if op.phase == PHASE_POST)
    has_pre = any(op.phase == PHASE_PRE for op in half.ops)
    return f"{pre}-{post}" if has_pre else post


def _dump_length(wave: Wave) -> Optional[str]:
    def fmt(cs: int) -> str:
        """Shortest text that §2.3 reads back as ``cs``: whole seconds up to
        100s (``600`` -> ``6``), fractional seconds for ≤ 100cs (``50`` ->
        ``0.5``), otherwise cs (``12000`` stays ``12000``: ``120`` would be
        read as centiseconds)."""
        if cs <= 100:
            return repr(cs / 100)
        if cs % 100 == 0 and cs // 100 <= 100:
            return str(cs // 100)
        return str(cs)

    if wave.length_range is not None:
        return f"{fmt(wave.length_range[0])}~{fmt(wave.length_range[1])}"
    if wave.length_cs is not None:
        return fmt(wave.length_cs)
    return None


def dump_shorthand(track: Track) -> str:
    """Render a shorthand track back to canonical text, e.g.
    ``'P6: PP|PP|PPSS|PP|PP|PPSS (6|6|6|6|6|6)'``.

    Lengths that are whole seconds (≤ 100s) are written in seconds, others
    in cs (both re-parse to the same cs under §2.3). The length list is omitted
    unless every wave has one. Waves whose selector is not ``(i,)`` are
    written in ``wN:`` per-wave mode.
    """
    per_wave = any(w.selector != (i,) for i, w in enumerate(track.waves, 1))
    wave_texts = []
    for w in track.waves:
        t = _dump_half(w.top)
        if w.bottom is not None:
            t += "/" + _dump_half(w.bottom)
        if per_wave:
            t = f"w{w.selector[0]}:{t}"
        wave_texts.append(t)
    out = (" ".join if per_wave else "|".join)(wave_texts)
    if track.rhythm is not None:
        out = f"{track.rhythm.raw}: {out}"
    lengths = [_dump_length(w) for w in track.waves]
    if lengths and all(x is not None for x in lengths):
        out += " (" + "|".join(lengths) + ")"  # type: ignore[arg-type]
    return out
