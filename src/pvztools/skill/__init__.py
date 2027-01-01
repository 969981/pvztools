"""The agent skill that ships with pvztools.

A *skill* is a short instruction file an AI coding agent (Claude Code and
others) loads when a task matches it.  This one tells an agent how to use
pvztools: the offline track / lineup tools, the permission flags, the live
workflow and the rules for working on a running game.  It is package data,
so it always describes the installed version.

    pvztools skill                  # where the files are, how to install them
    pvztools skill show [--lang zh]
    pvztools skill install          # copy to ~/.claude/skills/pvztools/

``SKILL.md`` is the English text, ``SKILL.zh-CN.md`` the same in Chinese.
"""
from __future__ import annotations

import pathlib
from dataclasses import dataclass, field
from importlib.resources import files
from typing import Dict, List, Optional, Union

__all__ = ["SKILL_NAME", "SKILL_FILES", "skill_text", "skill_files", "default_skills_dir",
           "install_skill", "InstallResult"]

#: folder name of the installed skill (and the ``name:`` of its front matter)
SKILL_NAME = "pvztools"
#: the files of the skill, English first
SKILL_FILES = ("SKILL.md", "SKILL.zh-CN.md")
_LANG_FILE = {"en": "SKILL.md", "zh": "SKILL.zh-CN.md"}


def skill_text(lang: str = "en") -> str:
    """The skill's text: ``"en"`` (``SKILL.md``) or ``"zh"`` (``SKILL.zh-CN.md``)."""
    try:
        name = _LANG_FILE[str(lang).lower()[:2]]
    except KeyError:
        raise ValueError("lang must be 'en' or 'zh', got %r" % (lang,))
    return (files(__name__) / name).read_text(encoding="utf-8")


def skill_files() -> Dict[str, str]:
    """``{file name: text}`` of every file of the skill."""
    return {name: (files(__name__) / name).read_text(encoding="utf-8") for name in SKILL_FILES}


def default_skills_dir() -> pathlib.Path:
    """Where Claude Code looks for a user's own skills: ``~/.claude/skills``."""
    return pathlib.Path.home() / ".claude" / "skills"


@dataclass
class InstallResult:
    """What :func:`install_skill` did."""

    path: pathlib.Path                                   #: the skill's folder
    written: List[str] = field(default_factory=list)     #: files created or replaced
    unchanged: List[str] = field(default_factory=list)   #: files that already had this content


def install_skill(skills_dir: Optional[Union[str, pathlib.Path]] = None, *, force: bool = False) -> InstallResult:
    """Copy the skill into ``<skills_dir>/pvztools/`` (default
    :func:`default_skills_dir`; pass a project's ``.claude/skills`` to
    install it for that project only).

    A file that is already there with other content is not replaced unless
    ``force`` -- it may be an older version or the user's own edit -- and
    then nothing at all is written (:class:`FileExistsError`)."""
    root = pathlib.Path(skills_dir) if skills_dir is not None else default_skills_dir()
    target = root / SKILL_NAME
    texts = skill_files()
    result = InstallResult(target)
    differing = []
    for name, text in texts.items():
        dest = target / name
        if dest.is_file():
            if dest.read_text(encoding="utf-8").replace("\r\n", "\n") == text.replace("\r\n", "\n"):
                result.unchanged.append(name)
                continue
            differing.append(name)
        result.written.append(name)
    if differing and not force:
        raise FileExistsError("%s already has a different %s; pass force=True (--force) to replace it"
                              % (target, ", ".join(differing)))
    target.mkdir(parents=True, exist_ok=True)
    for name in result.written:
        (target / name).write_text(texts[name], encoding="utf-8", newline="\n")
    return result
