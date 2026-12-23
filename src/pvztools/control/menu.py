"""Main-menu / award-screen navigation through game calls (no clicks).

GOTY Steam 1.2.0.1096 only (profile functions ``game_selector_clicked_adventure``
and ``award_start_button``).  Conventions and object paths are derived in
:mod:`pvztools.control.chooser_mem` (analysis (e) / (f)):

* ``GameSelector::ClickedAdventure`` ``0x450B90`` -- ``push this; call``
  (``ret 4``); the selector is ``LawnApp + lawn_app.game_selector``.  It only
  *starts* the zombie-hand animation; ``GameSelector::Update`` opens the
  level when it ends, so the ui (1 -> 2 chooser / 3 level) is polled.
* ``AwardScreen::StartButtonPressed`` ``0x40A310`` -- ``push this; call``
  (``ret 4``); the screen is ``LawnApp + 0x878`` and exists while
  ``game_ui == 5``.  It does nothing while a dialog is open.

* ``LawnApp::KillGameSelector`` ``0x454720`` + ``LawnApp::PreNewGame``
  ``0x4541D0`` (:meth:`MainMenu.start_mode`, profile functions
  ``lawn_app_kill_game_selector`` / ``lawn_app_pre_new_game``) -- both take
  ``this`` in ESI; ``PreNewGame(mode, lookForSavedGame)`` pops its two stack
  args.  This is the pair ``GameSelector::Update`` itself calls at
  ``0x44FA43`` / ``0x44FA82`` once the Adventure animation is over, with the
  mode replaced: nothing on that path checks whether the mode is unlocked,
  so a profile that has not finished Adventure can still open Survival:
  Endless.  The profile is not touched; the game writes that mode's save
  file when the level is left, as for any level.

All are *transition* fragments (``Fragment.needs_main_loop == False``):
the executor keeps ``main_loop_block`` on for the whole remote call (as
Toolkit does for every call -- releasing it mid-handler let the game thread
race ours inside UI code and the process died) with the longer transition
timeout, and the ui is polled here *after* the call returned, with the loop
free -- never hold ``main_loop_block`` while waiting for a screen switch (a
timeout releases the patch and raises).  Preconditions before the
call: the exact ui (1 / 5), object pointer non-null and inside a committed
region (:func:`~pvztools.control.chooser_mem.require_object`).
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional

from .backends import BackendError
from .chooser_mem import APP_AWARD_SCREEN, require_object
from .conv import Fragment, convention_for
from .window import UI_CHOOSER, UI_LEVEL, UI_MENU

__all__ = ["MainMenu", "MenuError", "AwardNeedsUser", "AWARD_FOLLOWUPS", "UI_AWARD",
           "START_MODES_VERIFIED", "SELECTOR_STARTING_GAME"]

UI_AWARD = 5

#: ``GameSelector::mStartingGame`` (byte): set by ``ClickedAdventure`` while
#: the zombie-hand animation runs (``GameSelector::Update`` ``0x44FA14``:
#: ``cmp byte ptr [ebp+0xE4], 0``).  The selector is about to start a level
#: on its own then, so :meth:`MainMenu.start_mode` refuses.
SELECTOR_STARTING_GAME = 0xE4

#: Modes :meth:`MainMenu.start_mode` accepts without ``allow_other=True``:
#: Survival normal / hard / endless (``GameMode`` 1..15).  They all open an
#: ordinary planting board with a seed chooser.  Other modes (Zen Garden,
#: Tree of Wisdom, the intro, puzzles ...) take screen paths of their own
#: that were not analysed.
START_MODES_VERIFIED = frozenset(range(1, 16))


class MenuError(BackendError):
    """Precondition failure of a menu navigation call."""


class AwardNeedsUser(MenuError):
    """The award screen's *Continue* leads into something the game runs as a
    modal screen inside that very call, so it has to be clicked by a person
    (or by real input on the game's own thread), not by a remote call."""


#: Adventure: ``PlayerInfo.level`` values (the *next* level, as it reads while
#: the award screen is up) at which ``AwardScreen::StartButtonPressed``
#: (``0x40A310``) does more than start the next level.  Read from the exe:
#: for 15, 25, 35 and 42 it opens a screen and then calls that screen's
#: ``WaitForResult`` (vtable ``+300``) -- a message loop that runs inside the
#: call; for 45 it starts the Zen Garden tutorial instead of a level.
#: Calling it from an injected thread at level 35 crashed the game
#: ("Fatal Error!", live 2026-12-09 after Adventure 4-4).  Which screen each
#: one is comes from the calls it makes (``StoreScreen::SetupForIntro`` for
#: 25 / 35 / 42, ``ZenGarden::SetupForZenTutorial`` for 45); the one at 15 was
#: not identified.
AWARD_FOLLOWUPS: Dict[int, str] = {
    15: "一段游戏内的界面（2-4 之后）",
    25: "戴夫的商店（3-4 之后）",
    35: "戴夫的商店（4-4 之后）",
    42: "戴夫的商店（5-1 之后）",
    45: "禅境花园教程（5-4 之后）",
}
#: After 5-10 (``level`` back to 1 with Adventure finished at least once).
AWARD_FOLLOWUP_ENDING = "通关后的结尾：僵尸的信和制作人员名单（5-10 之后）"


class MainMenu:
    """Navigate main menu / award screen by remote calls.

    ``observer`` is optional (``game().ui`` / ``lawn_ptr()``); without it
    the ui and the LawnApp pointer are read through ``session``.
    """

    def __init__(self, session: Any, profile: Any, executor: Any, observer: Any = None, *,
                 conv: Any = None, sleep: Optional[Callable[[float], None]] = None,
                 clock: Optional[Callable[[], float]] = None, window: Any = None) -> None:
        self.session = session
        self.profile = profile
        self.executor = executor
        self.observer = observer
        #: optional :class:`~pvztools.control.window.GameWindow`: when given,
        #: :meth:`start_mode` refuses while ``dialog_count()`` reports a dialog
        self.window = window
        self.conv = conv if conv is not None else convention_for(profile)
        self._sleep = sleep or time.sleep
        self._clock = clock or time.monotonic
        self.history: List[Fragment] = []
        fns = getattr(profile, "functions", {}) or {}
        fam = getattr(profile, "conventions", None) or getattr(profile, "family", None)
        missing = [n for n in ("game_selector_clicked_adventure", "award_start_button") if n not in fns]
        if fam != "goty" or missing:
            raise MenuError("菜单远程调用只支持 GOTY Steam 1.2.0.1096（profile %s 缺 %s）"
                            % (getattr(profile, "id", "?"), missing or fam))

    # -- state ----------------------------------------------------------------------
    @property
    def dry_run(self) -> bool:
        safety = getattr(self.executor, "safety", None)
        return bool(getattr(safety, "dry_run", False) or getattr(self.executor, "dry_run", False))

    def lawn(self) -> int:
        if self.observer is not None:
            return int(self.observer.lawn_ptr() or 0)
        return int(self.session.read_ptr(self.profile.globals.lawn_app))

    def ui(self) -> int:
        if self.observer is not None:
            return int(self.observer.game().ui)
        lawn = self.lawn()
        return self.session.read_i32(lawn + int(self.profile.lawn_app.game_ui)) if lawn else 0

    def game_selector_ptr(self) -> int:
        lawn = self.lawn()
        return self.session.read_ptr(lawn + int(self.profile.lawn_app.game_selector)) if lawn else 0

    def award_ptr(self) -> int:
        lawn = self.lawn()
        return self.session.read_ptr(lawn + APP_AWARD_SCREEN) if lawn else 0

    def award_followup(self) -> Optional[str]:
        """What the award screen's *Continue* leads into when it is not simply
        the next level (:data:`AWARD_FOLLOWUPS`), else ``None``.  Adventure
        only; the level read is ``PlayerInfo.level``, which already names the
        *next* level while the award screen is up."""
        lawn = self.lawn()
        if not lawn:
            return None
        try:
            if self.session.read_i32(lawn + int(self.profile.lawn_app.game_mode)) != 0:
                return None
            pinfo = self.session.read_ptr(lawn + int(self.profile.lawn_app.player_info))
            if not pinfo:
                return None
            level = self.session.read_i32(pinfo + int(self.profile.player_info.level))
            finished = self.session.read_i32(pinfo + int(self.profile.player_info.playthrough))
        except Exception:  # noqa: BLE001 -- layout not in this profile: nothing to say
            return None
        if int(level) == 1 and int(finished) >= 1:
            # just beat 5-10: Continue shows the zombies' note and then the
            # credits (``ShowAwardScreen(1, 0)`` / ``ShowCreditScreen`` in
            # ``StartButtonPressed``).  Not analysed for what runs inside the
            # call, and it is the ending: leave it to the person.
            return AWARD_FOLLOWUP_ENDING
        return AWARD_FOLLOWUPS.get(int(level))

    # -- plumbing ---------------------------------------------------------------------
    def _check(self, action: str, ui: int) -> None:
        cur = self.ui()
        if cur != ui:
            raise MenuError("%s：需要 game_ui=%d，现在 game_ui=%d" % (action, ui, cur))
        chk = getattr(self.executor, "check", None)
        if chk is not None:
            chk(action, ui=(ui,))

    def _object(self, ptr: int, what: str, size: int = 4) -> int:
        """Non-null + committed-region gate for a screen object pointer."""
        return require_object(self.session, ptr, what, size, error=MenuError)

    def _run(self, frag: Fragment, name: str) -> Any:
        """Submit ``frag``; transition fragments (``needs_main_loop`` False)
        run with ``transition=True`` (longer timeout; loop blocked for the whole call)."""
        self.history.append(frag)
        kw: Dict[str, Any] = {}
        if not getattr(frag, "needs_main_loop", True):
            kw["transition"] = True
        return self.executor.run(frag.asm, name=name, extra_patches=tuple(frag.required_patches), **kw)

    def _poll_ui(self, accept: Callable[[int], bool], wait: float) -> Optional[int]:
        if self.dry_run:
            return None
        deadline = self._clock() + max(0.0, float(wait))
        while True:
            ui = self.ui()
            if accept(ui):
                return ui
            if self._clock() >= deadline:
                return None
            self._sleep(0.1)

    # -- actions ----------------------------------------------------------------------
    def start_adventure(self, wait: float = 10.0) -> Optional[int]:
        """``GameSelector::ClickedAdventure`` from the main menu (``ui == 1``);
        waits up to ``wait`` s for ``ui`` 2 (seed chooser) or 3 (levels
        without a chooser).  Returns the new ui, ``None`` on timeout / dry run."""
        self._check("开始冒险模式", UI_MENU)
        sel = self._object(self.game_selector_ptr(), "开始冒险模式：LawnApp.game_selector", 0xE8)
        frag = self.conv.game_selector_adventure(sel, terminate=True)
        # transition: loop blocked for the whole call, released when it returns;
        # poll the ui afterwards with the loop free
        self._run(frag, "game_selector_adventure")
        return self._poll_ui(lambda u: u in (UI_CHOOSER, UI_LEVEL), wait)

    def start_mode(self, mode: Any, *, look_for_saved: bool = False, allow_other: bool = False,
                   wait: float = 15.0) -> Optional[int]:
        """Start game mode ``mode`` from the main menu (``ui == 1``) without
        going through the mode screens -- so without their unlock check:
        ``LawnApp::KillGameSelector`` then ``LawnApp::PreNewGame(mode,
        look_for_saved)`` in one transition call (module doc).  Waits up to
        ``wait`` s for ``ui`` 2 (seed chooser) or 3; returns the new ui,
        ``None`` on timeout / dry run.

        ``mode`` is a :class:`~pvztools.control.levels.GameMode` or its
        number (13 = Survival: Endless, pool).  ``look_for_saved=False``
        (default) always starts a **new** game and erases that mode's saved
        game, like the game does for a fresh start; ``True`` resumes the
        saved game when there is one.

        Refused (:class:`MenuError`, nothing injected): not on the main menu,
        no ``GameSelector``, the Adventure start animation is running, a
        dialog is open (when ``window`` was given and can tell), a mode
        outside :data:`START_MODES_VERIFIED` without ``allow_other=True``."""
        from .levels import GameMode

        try:
            gm = GameMode(int(mode))
        except ValueError:
            raise MenuError("进入游戏模式：%r 不是已知的 GameMode" % (mode,))
        if int(gm) not in START_MODES_VERIFIED and not allow_other:
            raise MenuError("进入游戏模式：%s (%d) 不在已分析的范围内（生存模式 1..15）；"
                            "确实要试请传 allow_other=True" % (gm.name, int(gm)))
        missing = [n for n in ("lawn_app_kill_game_selector", "lawn_app_pre_new_game")
                   if n not in (getattr(self.profile, "functions", {}) or {})]
        if missing:
            raise MenuError("进入游戏模式：profile %s 缺函数 %s" % (getattr(self.profile, "id", "?"), missing))
        self._check("进入游戏模式", UI_MENU)
        sel = self._object(self.game_selector_ptr(), "进入游戏模式：LawnApp.game_selector", 0xE8)
        if self.session.read(sel + SELECTOR_STARTING_GAME, 1)[0]:
            raise MenuError("进入游戏模式：主菜单正在开始冒险模式（mStartingGame），不能再切模式")
        n_dialogs = self.window.dialog_count() if self.window is not None else None
        if n_dialogs:
            raise MenuError("进入游戏模式：有 %d 个对话框开着，先关掉" % n_dialogs)
        lawn = self._object(self.lawn(), "进入游戏模式：LawnApp")
        frag = self.conv.start_game_mode(lawn, int(gm), look_for_saved=bool(look_for_saved), terminate=True)
        # transition: loop blocked for the whole call, released when it returns;
        # poll the ui afterwards with the loop free
        self._run(frag, "start_game_mode")
        return self._poll_ui(lambda u: u in (UI_CHOOSER, UI_LEVEL), wait)

    def award_continue(self, wait: float = 10.0) -> Optional[int]:
        """``AwardScreen::StartButtonPressed`` on the award screen (``ui == 5``);
        waits for the ui to leave 5.  Returns the new ui, ``None`` on
        timeout / dry run."""
        self._check("奖励界面继续", UI_AWARD)
        follow = self.award_followup()
        if follow:
            raise AwardNeedsUser(
                "奖励界面继续：这一步后面是%s。游戏会在这次调用里跑一段模态界面，"
                "从远程线程调用会把游戏弄崩（2026-12-09 在冒险 4-4 之后实机崩过一次）；"
                "请在游戏里手动点「继续」并点完那段界面" % follow)
        # The ui turns 5 a moment before LawnApp+0x878 (the AwardScreen) is
        # assigned.  Seen live 2026-12-09 after Adventure 4-1: the call arrived
        # in that gap and failed with "AwardScreen 为空", leaving the award
        # screen up.  Give the screen a few seconds to exist before judging.
        ptr = self.award_ptr()
        deadline = self._clock() + min(max(float(wait), 0.0), 5.0)
        while not ptr and not self.dry_run and self._clock() < deadline:
            self._sleep(0.05)
            ptr = self.award_ptr()
        award = self._object(ptr, "奖励界面继续：LawnApp+0x878 (AwardScreen)")
        frag = self.conv.award_start(award, terminate=True)
        # transition: loop blocked for the whole call, released when it returns;
        # poll the ui afterwards with the loop free
        self._run(frag, "award_start")
        return self._poll_ui(lambda u: u != UI_AWARD, wait)

    def __repr__(self) -> str:
        return "MainMenu(profile=%s)" % getattr(self.profile, "id", "?")
