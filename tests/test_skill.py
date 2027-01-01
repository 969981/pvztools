"""The agent skill bundled with the package (pvztools.skill, `pvztools skill`)."""
import re

import pytest

from pvztools import skill
from pvztools.cli.__main__ import EXIT_ERROR, EXIT_OK, build_parser, main


def _commands(text):
    """``(command, subcommand)`` of every ``pvztools ...`` that starts a code-block line or a code span."""
    out = set()
    for m in re.finditer(r"(?:`|^)pvztools ([a-z][a-z-]*)(?: ([a-z][a-z-]*))?", text, re.M):
        out.add((m.group(1), m.group(2)))
    return out


def _parser_commands():
    top = {}
    parser = build_parser()
    for action in parser._subparsers._group_actions:
        for name, sub in action.choices.items():
            subs = set()
            if sub._subparsers is not None:
                for a in sub._subparsers._group_actions:
                    subs |= set(a.choices)
            top[name] = subs
    return top


def test_both_languages_are_there_with_the_same_front_matter_name():
    en, zh = skill.skill_text("en"), skill.skill_text("zh")
    for text in (en, zh):
        assert text.startswith("---\nname: pvztools\ndescription: ")
        assert text.count("---\n") >= 2
    assert "SKILL.zh-CN.md" in en and "SKILL.md" in zh
    assert set(skill.skill_files()) == {"SKILL.md", "SKILL.zh-CN.md"}
    with pytest.raises(ValueError):
        skill.skill_text("fr")


def test_every_command_in_the_skill_exists():
    known = _parser_commands()
    for lang in ("en", "zh"):
        for cmd, sub in _commands(skill.skill_text(lang)):
            assert cmd in known, (lang, cmd)
            if sub is not None and known[cmd]:
                assert sub in known[cmd], (lang, cmd, sub)


def test_the_two_languages_say_the_same_things():
    en, zh = skill.skill_text("en"), skill.skill_text("zh")
    assert _commands(en) == _commands(zh)
    assert re.findall(r"^#+ ", en, re.M) == re.findall(r"^#+ ", zh, re.M)            # same outline
    assert sorted(re.findall(r"--[a-z][a-z-]*", en)) == sorted(re.findall(r"--[a-z][a-z-]*", zh))
    number = re.compile(r"(?<![\w.])\d{3,5}(?!\w|\.\d)")
    assert sorted(number.findall(en)) == sorted(number.findall(zh))


def test_numbers_in_the_skill_are_the_package_constants():
    import importlib

    from pvztools.schema import timing as T

    E = importlib.import_module("pvztools.schema.track.expand")
    text = skill.skill_text("en")
    for value in (T.WAVE_MIN_LEN, T.COB_CD, T.COB_FLIGHT_LAND, T.COB_FLIGHT_WATER, T.COB_FLIGHT_ROOF,
                  T.ICE_ACTIVATE_NIGHT, T.ICE_ACTIVATE_DAY, T.ASH_EFFECT, T.SQUASH_EFFECT, T.IMITATER_EXTRA,
                  T.DOOM_CRATER_CS, T.FODDER_CD, E.HUGE_WAVE_KEEP_FROM_CS, E.HUGE_WAVE_COB_EFFECT_CS,
                  E.DEFAULT_COB_EFFECT_CS, E.REFRESH_DELAY_CS):
        assert re.search(r"(?<!\d)%d(?!\d)" % value, text), value
    assert (T.WAVE_MIN_LEN, T.COB_CD, T.DOOM_CRATER_CS) == (601, 3475, 18000)


def test_the_sample_track_of_the_skill_parses_and_lints_clean():
    from pvztools.schema.track.lint import ERROR, WARNING, lint
    from pvztools.schema.track.pvzt import parse_pvzt

    text = skill.skill_text("en")
    sample = re.search(r"```\n(scene: PE\n.*?)```", text, re.S).group(1)
    assert sample in skill.skill_text("zh")
    issues = lint(parse_pvzt(sample))
    assert not [d for d in issues if d.level in (ERROR, WARNING)], issues


def test_install_copies_refuses_and_forces(tmp_path):
    res = skill.install_skill(tmp_path)
    assert res.path == tmp_path / "pvztools" and sorted(res.written) == ["SKILL.md", "SKILL.zh-CN.md"]
    assert (res.path / "SKILL.md").read_text(encoding="utf-8") == skill.skill_text("en")
    again = skill.install_skill(tmp_path)
    assert again.written == [] and sorted(again.unchanged) == ["SKILL.md", "SKILL.zh-CN.md"]
    (res.path / "SKILL.md").write_text("mine", encoding="utf-8")
    (res.path / "SKILL.zh-CN.md").unlink()
    with pytest.raises(FileExistsError):
        skill.install_skill(tmp_path)
    assert (res.path / "SKILL.md").read_text(encoding="utf-8") == "mine"          # nothing was written
    assert not (res.path / "SKILL.zh-CN.md").exists()
    forced = skill.install_skill(tmp_path, force=True)
    assert sorted(forced.written) == ["SKILL.md", "SKILL.zh-CN.md"]
    assert (res.path / "SKILL.md").read_text(encoding="utf-8") == skill.skill_text("en")


def test_cli_skill(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("PVZTOOLS_LANG", "en")
    assert main(["skill"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "pvztools skill install" in out and "pvztools skill show" in out
    assert main(["skill", "show", "--lang", "zh"]) == EXIT_OK
    assert capsys.readouterr().out == skill.skill_text("zh")
    assert main(["skill", "install", "--dir", str(tmp_path)]) == EXIT_OK
    assert (tmp_path / "pvztools" / "SKILL.md").is_file()
    assert main(["skill", "install", "--dir", str(tmp_path)]) == EXIT_OK              # already up to date
    (tmp_path / "pvztools" / "SKILL.md").write_text("old", encoding="utf-8")
    assert main(["skill", "install", "--dir", str(tmp_path)]) == EXIT_ERROR
    assert "--force" in capsys.readouterr().err
    assert main(["skill", "install", "--dir", str(tmp_path), "--force"]) == EXIT_OK
    assert (tmp_path / "pvztools" / "SKILL.md").read_text(encoding="utf-8") == skill.skill_text("en")


def test_default_skills_dir_is_the_users_claude_folder():
    d = skill.default_skills_dir()
    assert d.parts[-2:] == (".claude", "skills")
