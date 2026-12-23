"""Play a run of adventure levels back to back (the *campaign* orchestrator).

:class:`Campaign` loops the proven single-level pieces -- the main menu
(:class:`~pvztools.control.menu.MainMenu`), the intro cutscene
(:class:`~pvztools.control.cutscene.Cutscene`), the memory seed chooser
(:class:`~pvztools.control.chooser_mem.MemoryChooser`) and the strict
fixed-cycle level runner (:func:`pvztools.control.play.play_one_level`) --
so one call drives several levels:

    Campaign(game, count=3).run()          # play the next 3 adventure levels
    Campaign(game, auto=True).run()         # play until a non-adventure level

Each iteration reads ``game.ui`` and advances the state machine:

* ``ui 5`` (award screen)  -> :meth:`MainMenu.award_continue`;
* ``ui 1`` (main menu)     -> :meth:`MainMenu.start_adventure`;
* ``ui 2`` (seed chooser)  -> :func:`classify` the level (informational);
  the campaign **tries** every plant-defense level -- conveyor levels and the
  final boss included, because plants are placed with a direct ``PutPlant``
  call that bypasses the seed bank -- and only **stops** on a level where
  planting is meaningless (I,Zombie / Vasebreaker) or the classifier reports
  ``plantable=False``; otherwise skip the Crazy Dave talk and memory-choose +
  start;
* ``ui 3`` (in a level)    -> :func:`classify`; stop only on a non-plantable
  level, else :func:`play_one_level` with the scene-default
  八炮 lineup (``lineup=`` overrides it for every level), then collect the
  level-end award and continue past the award screen.

``Campaign(game, brute=True)`` does not play the levels, it clears them:
nothing is planted or fired, every zombie is marked dying as it shows up and
the wait between waves is cut short (:func:`pvztools.control.play._brute_loop`).
The menus, the seed chooser and the award screens are handled as above.  It is
for getting a save past levels; Adventure only.

Every level becomes a :class:`~pvztools.control.play.LevelReport`; the run
returns a :class:`CampaignReport` that aggregates them
(:meth:`CampaignReport.to_markdown` / :meth:`CampaignReport.to_json`).  A
``finally`` always releases every code patch that was left enabled (the
single controller mutex itself is released by :meth:`Game.close`).
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional, Sequence

from .play import (DEFAULT_SEEDS, LevelReport, UI_AWARD, UI_CHOOSER, UI_LEVEL, UI_LOST, UI_MENU,
                   default_lineup, play_one_level)

__all__ = ["Campaign", "CampaignReport", "classify", "TRY_AGAIN_POINT"]

#: The "Try Again" button of the GAME OVER dialog, as a point of the game's
#: 800x600 picture.  Measured on a screenshot of the GOTY Steam 1096 English
#: build on 2026-12-09 (Adventure 5-5 lost): the button spans x 290-494,
#: y 348-386.  Adventure only -- other modes add lines to the dialog, which
#: moves the button.
TRY_AGAIN_POINT = (392, 367)


# --------------------------------------------------------------------------- classify
def _fallback_classify(game: Any) -> SimpleNamespace:
    """Best-effort classification when :mod:`pvztools.control.levels` is not
    present: adventure == ``game_mode 0``; scene / level from the board when
    one exists."""
    from ..schema.enums import Scene

    mode = int(getattr(game, "mode", 0) or 0)
    scene: Optional[str] = None
    level: Optional[int] = None
    try:
        b = game.board
        scene = Scene(int(b.scene)).code
        level = int(getattr(b, "level", 0) or 0)
    except Exception:  # noqa: BLE001 -- no board (menu / award): unknown
        pass
    is_adv = mode == 0
    return SimpleNamespace(scene=scene, level=level, mode=mode, is_adventure=is_adv,
                           plantable=is_adv, kind="adventure" if is_adv else "minigame",
                           reason="" if is_adv else "非冒险模式 (game_mode=%d)" % mode)


def classify(game: Any) -> Any:
    """Classify the current level.  Delegates to
    :func:`pvztools.control.levels.classify` when that (concurrently written)
    module is available, else :func:`_fallback_classify`.  The result carries
    at least ``scene`` (code), ``level``, ``is_adventure``, ``plantable``,
    ``kind`` and ``reason``."""
    try:
        from .levels import classify as _classify

        return _classify(game)
    except Exception:  # noqa: BLE001 -- module not present yet
        return _fallback_classify(game)


def _is_adventure(cls: Any) -> bool:
    """Whether the classification is a mode-0 *adventure* level.

    The fallback classifier (:func:`_fallback_classify`) sets an explicit
    ``is_adventure`` flag; the real :func:`pvztools.control.levels.classify`
    (a :class:`~pvztools.control.levels.LevelInfo`) does not -- it carries the
    raw ``game_mode`` int as ``mode`` instead, and adventure is ``mode == 0``.
    Prefer the explicit flag when present, else derive it from ``mode``; an
    unreadable mode (``None``) passes (unknowns are not blocked here)."""
    flag = getattr(cls, "is_adventure", None)
    if flag is not None:
        return bool(flag)
    mode = getattr(cls, "mode", None)
    if mode is None:
        return True
    try:
        return int(mode) == 0
    except (TypeError, ValueError):
        return True


def _kind_name(cls: Any) -> Any:
    """The ``kind`` as a string: the real classifier's ``kind`` is a
    :class:`~pvztools.control.levels.LevelKind` enum (whose ``value`` is the
    community string, e.g. ``"conveyor"``); the fallback stores a plain
    string.  ``None`` stays ``None``."""
    kind = getattr(cls, "kind", None)
    return getattr(kind, "value", kind)


#: Level kinds where placing plants + firing cobs is meaningless, so the
#: campaign must not attempt them (you are the zombie side, or the goal is
#: smashing pots rather than growing plants).  Everything else -- including
#: conveyor-belt levels and the final boss -- is TRIED: we place the lineup
#: with PutPlant directly (bypassing the seed bank), so a conveyor bank does
#: not matter, and the user verified conveyor levels hard-play fine.
_NON_PLANTABLE_KINDS = frozenset({"i_zombie", "vasebreaker"})


def _plantable(cls: Any) -> bool:
    """TRY-THEN-STOP gating: attempt to play (place lineup + fire) on ANY
    level except the ones where planting is inherently impossible.

    We place plants via a direct ``PutPlant`` remote call, not through the
    seed bank, so the bank's shape (conveyor / normal) is irrelevant and
    conveyor levels play normally (user-verified 2026-08-22).  The boss
    level is attempted too (it may or may not fall to the death-flow -- the
    report says which).  Only ``i_zombie`` / ``vasebreaker`` -- where there
    is no plant-growing at all -- are refused.  An explicit
    ``plantable=False`` from the classifier is still honoured."""
    if getattr(cls, "plantable", True) is False:
        return False
    kind = _kind_name(cls)
    name = str(kind).lower() if kind is not None else ""
    if name == "vasebreaker" and getattr(cls, "plantable", None) is True and _is_adventure(cls):
        # Adventure 4-5 only: the level runner places the lineup and opens
        # every vase (play._open_vases).  The puzzle-mode stages stay refused.
        return True
    if name in _NON_PLANTABLE_KINDS:
        return False
    return True


def _skip_info(cls: Any, ui: int) -> Dict[str, Any]:
    # the real LevelInfo names the field ``adventure_level``; the fallback
    # classifier uses ``level`` -- accept either so the skip record is filled
    level = getattr(cls, "adventure_level", None)
    if level is None:
        level = getattr(cls, "level", None)
    return {
        "scene": getattr(cls, "scene", None),
        "level": level,
        "kind": _kind_name(cls),
        "reason": getattr(cls, "reason", None) or "不是可布阵的冒险关卡",
        "ui": ui,
    }


# --------------------------------------------------------------------------- report
@dataclass
class CampaignReport:
    """The outcome of a :class:`Campaign` run: the levels played, why it
    stopped, and a skip record when a non-adventure level ended the run."""
    target: int = 1
    auto: bool = False
    levels: List[LevelReport] = field(default_factory=list)
    skipped: Optional[Dict[str, Any]] = None
    stop: str = ""
    notes: List[str] = field(default_factory=list)
    released: List[str] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.levels)

    @property
    def played(self) -> int:
        return len(self.levels)

    @property
    def total_fires(self) -> int:
        return sum(int(l.fires) for l in self.levels)

    @property
    def total_collected(self) -> int:
        return sum(int(l.collected) for l in self.levels)

    @property
    def mean_abs_delta(self) -> Optional[float]:
        vals = [l.mean_abs_delta for l in self.levels if l.mean_abs_delta is not None]
        return (sum(vals) / len(vals)) if vals else None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "target": self.target, "auto": self.auto, "played": self.played,
            "total_fires": self.total_fires, "total_collected": self.total_collected,
            "mean_abs_delta": self.mean_abs_delta, "stop": self.stop, "skipped": self.skipped,
            "levels": [l.to_dict() for l in self.levels], "notes": list(self.notes),
            "released": list(self.released),
        }

    def to_json(self, indent: Optional[int] = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent, default=str)

    def to_markdown(self) -> str:
        """Chinese headings with English labels: header, per-level table,
        skip record."""
        mad = "-" if self.mean_abs_delta is None else "%.1f" % self.mean_abs_delta
        lines: List[str] = []
        lines.append("# 连关报告 (Campaign report)")
        lines.append("")
        lines.append("## 概要 (Header)")
        lines.append("")
        lines.append("| 项目 (item) | 值 (value) |")
        lines.append("|---|---|")
        lines.append("| 目标 (target) | %s |" % ("自动 (auto)" if self.auto else self.target))
        lines.append("| 已打关卡 (levels played) | %d |" % self.played)
        lines.append("| 总发炮组 (total fire pairs) | %d |" % self.total_fires)
        lines.append("| 总收集 (total collected) | %d |" % self.total_collected)
        lines.append("| 平均 |Δ| (mean abs delta) | %s cs |" % mad)
        lines.append("| 结束原因 (stop reason) | %s |" % (self.stop or "-"))
        lines.append("")
        lines.append("## 关卡 (Levels)")
        lines.append("")
        lines.append("| 关卡 (level) | 场景 (scene) | 阵型 (lineup) | 波数 (waves) | 发炮组 (fires) | "
                     "平均|Δ| (mean) | 收集 (collected) | 结果 (result) |")
        lines.append("|---:|---|---|---:|---:|---:|---:|---|")
        if self.levels:
            for l in self.levels:
                lines.append(l.to_row())
        else:
            lines.append("| - | - | - | - | 0 | - | 0 | (无 none) |")
        lines.append("")
        lines.append("## 跳过 (Skipped)")
        lines.append("")
        if self.skipped:
            sk = self.skipped
            lines.append("- 场景 / 关卡 (scene / level): %s / %s" % (sk.get("scene"), sk.get("level")))
            lines.append("- 类型 (kind): %s" % sk.get("kind"))
            lines.append("- 原因 (reason): %s" % sk.get("reason"))
        else:
            lines.append("- 无 (none)")
        if self.notes:
            lines.append("")
            lines.append("## 备注 (Notes)")
            lines.append("")
            lines.extend("- %s" % n for n in self.notes)
        lines.append("")
        return "\n".join(lines)


# --------------------------------------------------------------------------- campaign
class Campaign:
    """Drive the game through several adventure levels (module doc).

    ``count`` levels are played (``auto=True`` ignores it and plays until a
    non-adventure level / no progress).  ``lineup`` overrides the scene
    default for **every** level.  ``on_event`` receives ``{"event": ...}``
    dicts (``"level"`` after each level, ``"fire"`` from the firing loop,
    ``"skip"`` / ``"stop"``).

    Test hooks (each receives the game): ``play_level`` replaces
    :func:`play_one_level`; ``menu_factory`` / ``chooser_factory`` /
    ``cutscene_factory`` / ``collector_factory`` replace the default
    constructors; ``classify`` replaces :func:`classify`; ``sleep`` / ``clock``
    the wall clock.
    """

    def __init__(self, game: Any, *, count: int = 1, auto: bool = False, on_event: Any = None,
                 lineup: Any = None, cycle: float = 869, seeds: Optional[Sequence[Any]] = None,
                 foreground: bool = True, collect: bool = True, quiet: bool = False,
                 wait_ui_s: float = 20.0, settle_s: float = 0.5, max_iters: Optional[int] = None,
                 level_end_wait_s: float = 30.0, retry_wait_s: float = 300.0,
                 brute: bool = False, click_try_again: bool = False,
                 sleep: Optional[Callable[[float], None]] = None,
                 clock: Optional[Callable[[], float]] = None,
                 classify: Optional[Callable[[Any], Any]] = None,
                 play_level: Optional[Callable[..., LevelReport]] = None,
                 menu_factory: Optional[Callable[[Any], Any]] = None,
                 chooser_factory: Optional[Callable[[Any], Any]] = None,
                 cutscene_factory: Optional[Callable[[Any], Any]] = None,
                 collector_factory: Optional[Callable[[Any], Any]] = None) -> None:
        self.game = game
        self.count = max(1, int(count))
        self.auto = bool(auto)
        self.on_event = on_event
        self.lineup = lineup
        self.cycle = float(cycle)
        self.seeds = list(seeds) if seeds is not None else list(DEFAULT_SEEDS)
        self.foreground = bool(foreground)
        self.collect = bool(collect)
        self.quiet = bool(quiet)
        self.wait_ui_s = float(wait_ui_s)
        self.settle_s = float(settle_s)
        self.level_end_wait_s = float(level_end_wait_s)
        self.retry_wait_s = float(retry_wait_s)
        #: do not play the levels, clear them: every zombie is marked dying as
        #: it shows up (play._brute_loop).  Adventure only.
        self.brute = bool(brute)
        #: a run that starts on the GAME OVER dialog clicks "Try Again" itself
        #: instead of waiting for a person (:meth:`_try_again`)
        self.click_try_again = bool(click_try_again)
        self.max_iters = max_iters
        self._sleep = sleep or time.sleep
        self._clock = clock or time.monotonic
        self._classify_fn = classify
        self._play_level_fn = play_level or play_one_level
        self._menu_factory = menu_factory
        self._chooser_factory = chooser_factory
        self._cutscene_factory = cutscene_factory
        self._collector_factory = collector_factory
        self._menu: Any = None
        self._needs_user = ""
        self.report = CampaignReport(target=self.count, auto=self.auto)

    # -- helpers ---------------------------------------------------------------------
    def _note(self, msg: str) -> None:
        self.report.notes.append(msg)

    def _emit(self, event: Dict[str, Any]) -> None:
        if self.on_event is not None:
            try:
                self.on_event(event)
            except Exception:  # noqa: BLE001 -- a bad listener must not break the run
                pass

    def _classify(self) -> Any:
        if self._classify_fn is not None:
            return self._classify_fn(self.game)
        return classify(self.game)

    def _scene_code(self) -> Optional[str]:
        from ..schema.enums import Scene

        try:
            return Scene(int(self.game.board.scene)).code
        except Exception:  # noqa: BLE001
            return None

    @property
    def menu(self) -> Any:
        if self._menu is None:
            if self._menu_factory is not None:
                self._menu = self._menu_factory(self.game)
            else:
                from .menu import MainMenu

                g = self.game
                self._menu = MainMenu(g.session, g.profile, g._executor, g._observer)
        return self._menu

    def _chooser(self) -> Any:
        if self._chooser_factory is not None:
            return self._chooser_factory(self.game)
        from .chooser_mem import MemoryChooser

        g = self.game
        return MemoryChooser(g.session, g.profile, g._executor, g._observer, window=g.window)

    def _cutscene(self) -> Any:
        if self._cutscene_factory is not None:
            try:
                return self._cutscene_factory(self.game)
            except Exception:  # noqa: BLE001
                return None
        if not getattr(self.game, "remote", False):
            return None
        try:
            from .cutscene import Cutscene

            g = self.game
            return Cutscene(g.session, g.profile, g._executor, g._observer, window=g.window)
        except Exception:  # noqa: BLE001 -- unsupported build
            return None

    def _ui(self) -> int:
        return int(self.game.ui)

    def _wait_leave(self, ui: int, wait: Optional[float] = None) -> int:
        deadline = self._clock() + (self.wait_ui_s if wait is None else wait)
        while self._ui() == ui and self._clock() < deadline:
            self._sleep(0.1)
        return self._ui()

    def _wait_next_state(self) -> int:
        """After a level: wait for the ui to settle on a map / menu / chooser
        (anything but the level / award transition)."""
        deadline = self._clock() + self.wait_ui_s
        while self._clock() < deadline:
            ui = self._ui()
            if ui in (UI_MENU, UI_CHOOSER, UI_LEVEL):
                return ui
            self._sleep(0.1)
        return self._ui()

    # -- phases ----------------------------------------------------------------------
    def _prepare_window(self) -> None:
        if self.foreground:
            try:
                self.game.window.bring_to_foreground()
            except Exception as exc:  # noqa: BLE001 -- cosmetic
                self._note("bring_to_foreground: %s" % exc)
        self._keep_running()

    def _keep_running(self) -> None:
        """The game pauses whenever its window loses focus, and during a run
        of several levels the user will click somewhere else (seen live
        2026-12-09: the user typed in another window and Adventure 3-10 sat
        paused).  Keep it ticking with the ``background_running`` patch, as
        :meth:`PlaySession.prepare_window` does; :meth:`_release` turns it
        off again at the end of the run."""
        for obj in (getattr(self.game, "window", None), self.game):
            pm = getattr(obj, "patches", None) or getattr(obj, "_patches", None)
            if pm is None or not callable(getattr(pm, "enable", None)):
                continue
            try:
                pm.enable("background_running")
            except Exception as exc:  # noqa: BLE001 -- no patch grant / unknown build: run anyway
                self._note("background_running not enabled: %s" % exc)
            return

    def _choose(self) -> bool:
        """``ui 2`` -> ``ui 3``: skip the Crazy Dave talk, then memory-choose
        and start."""
        cs = self._cutscene()
        if cs is not None:
            try:
                cs.state()
                if cs.dialog_active():
                    cs.skip_dialog()
                cs.wait_ready_for_chooser(self.wait_ui_s)
            except Exception as exc:  # noqa: BLE001 -- best effort; the chooser re-checks
                self._note("cutscene: %s" % exc)
        if self._ui() == UI_LEVEL:
            # a level without a seed chooser (conveyor belt, Vasebreaker ...):
            # the intro pan ended and the level started by itself
            self._note("no seed chooser: the level started by itself")
            return True
        ch = self._chooser()
        try:
            return bool(ch.select_and_start(self.seeds, wait=self.wait_ui_s))
        except Exception as exc:  # noqa: BLE001
            # same case, caught a moment later: the ui left 2 for 3 between the
            # check above and the chooser's own (seen live 2026-12-09 on 3-10,
            # a conveyor level: "需要在选卡界面，现在 game_ui=3")
            if self._ui() == UI_LEVEL:
                self._note("no seed chooser: the level started by itself (%s)" % exc)
                return True
            # a real chooser failure: stop the run with a reason instead of a traceback
            self._note("chooser: %s" % exc)
            return False

    def _try_again(self, attempts: int = 8, gap_s: float = 2.5) -> bool:
        """Click the GAME OVER dialog's "Try Again" button; ``True`` once the
        ui has left the lost screen.

        It is a mouse click posted to the game window (the same input the
        seed chooser uses), so the game handles it on its own thread, in its
        own message loop -- not a remote call into a routine that opens a
        screen and waits, which is what crashed the game on 2026-12-09.  The
        dialog only appears some seconds after the level is lost; a click
        before that lands on the cut-scene and does no harm, hence the
        repeats.

        The clicks alternate between two readings of the point: mapped
        through the window's logical-to-physical calibration, and posted as
        the game's own pixels.  The calibration cannot be measured here (the
        modal dialog keeps mouse moves from the Board), and when the game
        window and this process differ in DPI awareness the two readings
        differ.  The wrong one lands on the dialog's body or, being modal,
        outside it: nothing happens.  The event says which one worked.

        ``False`` when there is no window to click or nothing happened: the
        caller then waits for a person."""
        win = getattr(self.game, "window", None)
        mapped = getattr(win, "click_logical", None)
        as_posted = getattr(win, "click_client", None)
        ways = [(name, fn) for name, fn in (("mapped", mapped), ("as posted", as_posted)) if callable(fn)]
        if not ways or not _is_adventure(self._classify()):
            return False
        for n in range(int(attempts)):
            name, click = ways[n % len(ways)]
            try:
                click(TRY_AGAIN_POINT[0], TRY_AGAIN_POINT[1], move=True)
            except Exception as exc:  # noqa: BLE001 -- no input grant / window gone
                self._note("try again: %s" % exc)
                return False
            if self._wait_leave(UI_LOST, gap_s) != UI_LOST:
                self._emit({"event": "try_again", "clicks": n + 1, "coords": name})
                self._note("try again: click %d (%s) left the lost screen" % (n + 1, name))
                return True
        self._note("try again: %d clicks at (%d, %d) did nothing" % ((int(attempts),) + TRY_AGAIN_POINT))
        return False

    def _playable(self, cls: Any) -> bool:
        """Whether the run goes on with this level.  ``brute`` plants nothing,
        so the seed bank and the level's own rules do not matter -- but it is
        kept to Adventure: in a puzzle such as I, Zombie the zombies on the
        board are the player's own."""
        if self.brute:
            return _is_adventure(cls)
        return _plantable(cls)

    def _play_level(self, scene: Optional[str]) -> LevelReport:
        name = self.lineup if self.lineup is not None else default_lineup(scene or "")
        # a scene default may be adapted to the level (roof: Umbrella Leaves
        # and Winter Melons); a lineup the caller asked for is left as it is
        lr = self._play_level_fn(self.game, lineup=name, cycle=self.cycle, collect=self.collect,
                                 foreground=self.foreground, on_event=self.on_event,
                                 sleep=self._sleep, clock=self._clock,
                                 collector_factory=self._collector_factory,
                                 reinforce=self.lineup is None, aim_leaks=True, brute=self.brute)
        return lr

    def _post_level(self) -> bool:
        """Collect the level-end award (the strict loop already grabs it while
        ``ui == 3``), then continue past the award screen.

        The level runner returns as soon as the board reports
        ``level_complete``; the game then stays on ``ui 3`` for a few more
        seconds while the award flies up and the screen fades, and only then
        shows the award screen.  Wait for that (bounded) before deciding --
        otherwise the loop would see ``ui 3`` again and count the finished
        level a second time, and a ``count``-limited run would walk away
        with the award screen still up (seen live 2026-12-09 on 3-8).

        Returns ``False`` when the ui never left the level."""
        if self._ui() == UI_LEVEL:
            self._wait_leave(UI_LEVEL, self.level_end_wait_s)
        ui = self._ui()
        if ui == UI_LEVEL:
            self._note("level end: ui still 3 after %.0fs" % self.level_end_wait_s)
            return False
        if ui == UI_AWARD:
            try:
                self.menu.award_continue(wait=self.wait_ui_s)
            except Exception as exc:  # noqa: BLE001 -- report, never retry
                self._note("award_continue: %s" % exc)
                if type(exc).__name__ == "AwardNeedsUser":
                    # Continue leads into the shop / the Zen Garden tutorial:
                    # a person has to click it (menu.AWARD_FOLLOWUPS)
                    self._needs_user = str(exc)
        return True

    def _release(self) -> List[str]:
        done: List[str] = []
        for obj in (getattr(self.game, "window", None), self.game):
            pm = getattr(obj, "patches", None) or getattr(obj, "_patches", None)
            if pm is not None and callable(getattr(pm, "disable", None)):
                for name in list(getattr(pm, "enabled", ()) or ()):
                    try:
                        pm.disable(name)
                        done.append(name)
                    except Exception as exc:  # noqa: BLE001
                        self._note("patch %s not released: %s" % (name, exc))
        self.report.released = done
        return done

    # -- run -------------------------------------------------------------------------
    def run(self) -> CampaignReport:
        r = self.report
        self._prepare_window()
        it = 0
        tried_again = False
        max_iters = int(self.max_iters) if self.max_iters is not None else self.count * 12 + 40
        try:
            while True:
                if not self.auto and len(r.levels) >= self.count:
                    r.stop = "count reached"
                    break
                it += 1
                if it > max_iters:
                    r.stop = "max iterations (%d)" % max_iters
                    break
                ui = self._ui()
                if ui == UI_AWARD:
                    try:
                        self.menu.award_continue(wait=self.wait_ui_s)
                    except Exception as exc:  # noqa: BLE001
                        self._note("award_continue: %s" % exc)
                        r.stop = ("奖励界面要手动点过去 (the award screen needs a person)"
                                  if type(exc).__name__ == "AwardNeedsUser" else "award_continue failed")
                        break
                    self._wait_leave(UI_AWARD)
                    continue
                if ui == UI_LOST:
                    # "The zombies ate your brains": the game sits on its
                    # try-again dialog.  A person clicks that; wait for it and
                    # take the level over from its first second, rather than
                    # start after it has run unattended (a level without a
                    # seed chooser begins at once).  With ``click_try_again``
                    # the run clicks the button itself, once, and falls back
                    # to waiting when that does nothing.
                    if self.click_try_again and not tried_again:
                        tried_again = True
                        if self._try_again():
                            continue
                    self._emit({"event": "waiting", "for": "try again", "seconds": self.retry_wait_s})
                    if self._wait_leave(UI_LOST, self.retry_wait_s) == UI_LOST:
                        r.stop = "关卡失败界面没有人点「再试一次」 (nobody clicked try again)"
                        break
                    continue
                if ui == UI_MENU:
                    new = self.menu.start_adventure(wait=self.wait_ui_s)
                    if new is None:
                        r.stop = "start_adventure failed"
                        break
                    continue
                if ui in (UI_CHOOSER, UI_LEVEL):
                    cls = self._classify()
                    if not self._playable(cls):
                        r.skipped = _skip_info(cls, ui)
                        r.stop = "非冒险 / 不可布阵关卡 (non-adventure level)"
                        self._emit({"event": "skip", **r.skipped})
                        break
                    scene = getattr(cls, "scene", None) or self._scene_code()
                    if ui == UI_CHOOSER:
                        ok = self._choose()
                        if not ok or self._ui() != UI_LEVEL:
                            r.stop = "选卡后未进入关卡 (chooser did not reach a level, ui=%d)" % self._ui()
                            break
                        continue
                    # ui == UI_LEVEL: play it
                    lr = self._play_level(scene)
                    r.levels.append(lr)
                    self._emit({"event": "level", "report": lr.to_dict()})
                    if not lr.ok:
                        r.stop = "关卡未完成 (level result: %s)" % lr.result
                        break
                    if not self._post_level():
                        r.stop = "关卡结束后界面没有离开关卡 (ui still 3 after the level)"
                        break
                    if self._needs_user:
                        r.stop = "奖励界面要手动点过去 (the award screen needs a person)"
                        break
                    self._wait_next_state()
                    continue
                r.skipped = {"reason": "未知界面 (unknown ui %d)" % ui, "ui": ui}
                r.stop = "未知界面 (unknown ui %d)" % ui
                break
            if not r.stop:
                r.stop = "count reached" if len(r.levels) >= self.count else "done"
        finally:
            self._release()
            self._emit({"event": "stop", "reason": r.stop, "played": r.played})
            if not self.quiet:
                print(self._finish_line(), flush=True)
        return r

    def _finish_line(self) -> str:
        r = self.report
        mad = "-" if r.mean_abs_delta is None else "%.1f" % r.mean_abs_delta
        return ("campaign finished: played=%d/%s stop=%s fires=%d collected=%d mean|Δ|=%s cs "
                "patches_released=%s"
                % (r.played, "auto" if self.auto else self.count, r.stop, r.total_fires,
                   r.total_collected, mad, ",".join(r.released) if r.released else "none"))

    def __repr__(self) -> str:
        return "Campaign(count=%s, auto=%s, played=%d)" % (self.count, self.auto, self.report.played)
