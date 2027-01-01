"""Bundled package data.

``lineups.json`` -- the ArrayDesign lineup catalogue (363 无尽阵型), exported
from LonelyStar's web lineup designer (http://lonelystar.org/ArrayDesign).
The working copy in ``docs/research/arraydesign-lineups.json`` is the same
file; this one is the canonical copy shipped in the wheel.

``lineups_extra.json`` -- a few lineups that are not in that catalogue
(indexes from 1000), each with its own ``source`` / ``credit``;
:func:`load_all_lineups` gives both lists together.

``jiuzhang.json`` -- 《九章阵华录》两副扑克 108 张卡：植吧公认的名阵谱系，
每张带卡面评述与（可对上时）指回 ``lineups.json`` 的下标。

``solutions.json`` -- 400 条「解」(轨道记谱), gathered 2026-08-25 from
wiki.pvz1.com (via web.archive.org) and 百度贴吧 植物大战僵尸吧.  Each entry
keeps the ``url`` it came from and, where the lineup exists in
``lineups.json``, a ``lineup_index`` back-reference.

license_note:
    The lineup catalogue was collected and published by LonelyStar
    (植吧 "囧丫乙", lonelystar.org).  Redistribution inside pvztools is by
    explicit permission of the author.  The data is *not* covered by the
    pvztools MIT license -- do not re-license or strip this attribution.

    ``solutions.json`` mixes two sources: wiki.pvz1.com is CC BY-SA 4.0
    (attribution + share-alike), and the 贴吧 entries are user-generated
    posts included with the forum moderators' permission.  Every entry
    carries its ``url``; keep it.
"""
from __future__ import annotations

import atexit
import contextlib
import json
import pathlib
from importlib.resources import as_file, files
from typing import Any, Dict, List

__all__ = [
    "lineups_path",
    "load_lineups",
    "load_lineups_raw",
    "load_extra_lineups",
    "load_all_lineups",
    "extra_lineups_path",
    "EXTRA_LINEUPS_FILE",
    "solutions_path",
    "load_solutions",
    "load_solutions_raw",
    "jiuzhang_path",
    "load_jiuzhang",
    "load_jiuzhang_raw",
    "LINEUPS_FILE",
    "SOLUTIONS_FILE",
    "JIUZHANG_FILE",
    "solutions_for",
    "best_solution",
    "lineup_index_of",
]

LINEUPS_FILE = "lineups.json"
EXTRA_LINEUPS_FILE = "lineups_extra.json"
SOLUTIONS_FILE = "solutions.json"
JIUZHANG_FILE = "jiuzhang.json"

#: Keeps ``as_file`` extractions (zipped installs) alive for the whole
#: process: the temporary file is removed only at interpreter exit.
_EXTRACTED = contextlib.ExitStack()
atexit.register(_EXTRACTED.close)
_EXTRACTED_PATHS: Dict[str, pathlib.Path] = {}


def _resource_path(name: str) -> pathlib.Path:
    """Filesystem path of a bundled JSON resource.

    Uses ``importlib.resources.files`` (py3.9+).  For a plain install the
    traversable *is* the file; for a zipped install (zipimport / egg) the
    resource is extracted with ``as_file`` and the extraction is kept alive
    for the process lifetime (an ``ExitStack`` closed ``atexit``), so the
    returned path stays valid -- it is captured once at CLI import.
    """
    res = files(__name__) / name
    try:
        p = pathlib.Path(str(res))
        if p.is_file():
            return p
    except Exception:  # pragma: no cover
        pass
    return _extracted(res, name)


def lineups_path():
    """Filesystem path of the bundled ``lineups.json`` (``pathlib.Path``)."""
    return _resource_path(LINEUPS_FILE)


def extra_lineups_path():
    """Filesystem path of the bundled ``lineups_extra.json`` (``pathlib.Path``)."""
    return _resource_path(EXTRA_LINEUPS_FILE)


def solutions_path():
    """Filesystem path of the bundled ``solutions.json`` (``pathlib.Path``)."""
    return _resource_path(SOLUTIONS_FILE)


def jiuzhang_path():
    """Filesystem path of the bundled ``jiuzhang.json`` (``pathlib.Path``)."""
    return _resource_path(JIUZHANG_FILE)


def _extracted(res: Any, key: str) -> pathlib.Path:
    """``as_file(res)`` whose context stays open until exit (memoised)."""
    p = _EXTRACTED_PATHS.get(key)
    if p is None or not p.is_file():
        p = pathlib.Path(_EXTRACTED.enter_context(as_file(res)))
        _EXTRACTED_PATHS[key] = p
    return p


def load_lineups_raw() -> Dict[str, Any]:
    """The whole JSON document (``source`` / ``license_note`` / ``lineups`` ...)."""
    return json.loads((files(__name__) / LINEUPS_FILE).read_text(encoding="utf-8"))


def load_lineups() -> List[Dict[str, Any]]:
    """The ``lineups`` list (363 entries: ``index`` / ``name`` / ``scene`` / ``raw`` ...)."""
    data = load_lineups_raw()
    entries = data["lineups"] if isinstance(data, dict) else data
    if not isinstance(entries, list):
        raise ValueError("%s: 期望 'lineups' 列表" % LINEUPS_FILE)
    return entries


def load_extra_lineups() -> List[Dict[str, Any]]:
    """Lineups outside the ArrayDesign catalogue (``index`` >= 1000; same
    keys as :func:`load_lineups` plus ``source`` / ``credit`` / ``note``)."""
    data = json.loads((files(__name__) / EXTRA_LINEUPS_FILE).read_text(encoding="utf-8"))
    return list(data["lineups"])


def load_all_lineups() -> List[Dict[str, Any]]:
    """:func:`load_lineups` followed by :func:`load_extra_lineups` -- what a
    lookup by name or index searches."""
    return load_lineups() + load_extra_lineups()


def load_solutions_raw() -> Dict[str, Any]:
    """The whole JSON document (``source`` / ``license_note`` / ``solutions`` ...)."""
    return json.loads((files(__name__) / SOLUTIONS_FILE).read_text(encoding="utf-8"))


def load_solutions() -> List[Dict[str, Any]]:
    """The ``solutions`` list (``raw`` / ``wave`` / ``scene`` / ``url`` ...).

    ``lineup_index`` points back into :func:`load_lineups` when the lineup is
    in the ArrayDesign catalogue; it is ``None`` otherwise (the wiki and 贴吧
    both cover lineups that catalogue does not have).
    """
    data = load_solutions_raw()
    entries = data["solutions"] if isinstance(data, dict) else data
    if not isinstance(entries, list):
        raise ValueError("%s: 期望 'solutions' 列表" % SOLUTIONS_FILE)
    return entries


def load_jiuzhang_raw() -> Dict[str, Any]:
    """The whole JSON document (``source`` / ``license_note`` / ``groups`` / ``cards``)."""
    return json.loads((files(__name__) / JIUZHANG_FILE).read_text(encoding="utf-8"))


def load_jiuzhang() -> List[Dict[str, Any]]:
    """《九章阵华录》的 108 张卡，地球文明扑克在前、地外文明扑克在后。

    ``lineup_index`` 指回 :func:`load_lineups`；为 ``None`` 表示那个阵不在
    ArrayDesign 的 363 个目录里（挂机 / 开局变体、分场地的二十炮等）。
    """
    data = load_jiuzhang_raw()
    entries = data["cards"] if isinstance(data, dict) else data
    if not isinstance(entries, list):
        raise ValueError("%s: 期望 'cards' 列表" % JIUZHANG_FILE)
    return entries


def solutions_for(*args, **kw):
    """见 :mod:`pvztools.data.solutions_index`（延迟导入，避免循环依赖）。"""
    from .solutions_index import solutions_for as _f
    return _f(*args, **kw)


def best_solution(*args, **kw):
    """见 :mod:`pvztools.data.solutions_index`。"""
    from .solutions_index import best_solution as _f
    return _f(*args, **kw)


def lineup_index_of(*args, **kw):
    """见 :mod:`pvztools.data.solutions_index`。"""
    from .solutions_index import lineup_index_of as _f
    return _f(*args, **kw)
