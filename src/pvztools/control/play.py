"""Play one level end to end (DESIGN §6.3 *play* orchestrator).

:class:`PlaySession` strings the pieces together::

    PlaySession(game, lineup="3C八炮", track="P4: PP|PP|PP|PP (869|869|869|869)",
                seeds=None, cob_col=8, backend="remote", auto_collect=True).run()

1. **window** -- ``foreground=True`` brings the game to the front *for
   viewing only*; when it stays unfocused :meth:`GameWindow.ensure_running`
   enables the ``background_running`` patch so the game keeps ticking.
2. **navigate** -- ``ui 5`` (award screen): :meth:`MainMenu.award_continue`;
   ``ui 1`` (main menu): :meth:`MainMenu.start_adventure` then wait for
   ``ui 2``; ``ui 2`` (level intro cutscene incl. the seed chooser): first
   the **cutscene step** -- :meth:`Cutscene.skip_dialog` advances a Crazy
   Dave talk line by line (the game's own ``AdvanceCrazyDaveDialog(true)``
   path) and :meth:`Cutscene.wait_ready_for_chooser` waits for
   ``mSeedChoosing`` -- then :meth:`MemoryChooser.select_and_start` with
   ``seeds`` (default :data:`DEFAULT_SEEDS`); when the memory chooser is
   not available for this build / grant it falls back to the click chooser
   (``game.chooser``, needs ``input=True``, started with ``retry=False`` so
   no dialog is ever closed automatically); then wait for ``ui 3``.
   **Never on a suspected dialog**: an error carrying
   ``dialog_suspected`` (:class:`~pvztools.control.chooser_mem.ChooserDialogError`,
   :class:`~pvztools.control.cutscene.CutsceneDialogError`) stops play
   with the cutscene state in the report -- no click-chooser fallback, no
   Escape, no blind clicks (2026-08-22 incident: ``OnStartButton`` during
   the talk + click fallback, process died).  **Never after a remote-call
   failure that may have left our thread inside the game** (a
   :class:`~pvztools.control.remote.RemoteCallError` -- timeout or
   ``thread_running``): the leaked thread may still be executing
   ``SeedChooserScreen`` code while the main loop has just been released,
   so posting clicks into the same screen is the very race the whole-call
   block removes -- play stops instead.
   **The click chooser never clicks during a Crazy Dave talk**: before any
   click (also in the input-only path, where no ``Cutscene`` helper exists)
   play reads :meth:`GameWindow.cutscene_dialog_active` (memory only, no
   remote grant needed) and waits up to ``wait_ui_s`` for the talk to end
   (the user may click through it); if it is still active play stops.
   ``game_ui == 2`` alone is not a chooser: a click during the talk is
   ``Board::MouseDown`` -> ``CutScene::MouseDown`` ->
   ``AdvanceCrazyDaveDialog(false)``, which at 1503 / 1553 opens the modal
   purchase dialog that the remaining seed / *Let's Rock* clicks would hit.
3. **level** -- ``place_lineup(lineup)`` (remote) and the optional seed slot
   rewrite (``slot_types``).
4. **execute** -- :class:`PlannedExecutor` with frame-locked cob fires (a
   cannon that is not ready at its planned tick is fired when it becomes
   ready and counted apart as ``cd-wait``) plus an :class:`AutoCollector`
   ticking on every clock poll.
   The executor is built here (``game.game_clock`` / ``game.backend`` /
   ``game.plan_track``) so the session owns it: with ``tail_timeout_s > 0``
   the executor does not return when the plan is exhausted while the level
   is still running (``ui 3``) -- it keeps polling / collecting (and, with
   ``tail_policy='repeat'``, re-fires the last cycle on later waves) until
   the level completes or the tail timeout.
5. **finish (tail)** -- after the executor returns the collector keeps
   ticking while ``ui == 3`` (the level-end award coin --
   ``AutoCollector.LEVEL_AWARD_TYPES`` -- must be picked up before the game
   moves on); on ``ui 5`` :meth:`award_continue` is called **once** (a
   failure is reported, never retried).  ``report.meta["tail"]`` carries
   the executor's tail plus ``session_seconds`` / ``session_collected`` /
   ``award_item_collected`` / ``award_continue``.
6. **release** -- in a ``finally``: ``executor.release()`` and the
   ``background_running`` patch are disabled, so no patch stays enabled
   after ``play`` (the game is never left frozen), and one line
   ``play finished: ...`` is printed (``quiet=True`` silences it).

The :class:`ExecutionReport` (``meta`` filled with version / lineup / track
/ scene / waves / phase log / tail) is returned.

Every phase is logged in :attr:`PlaySession.steps` and copied to
``report.meta["steps"]``; :meth:`ExecutionReport.to_markdown` renders it.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .backends import BackendError

__all__ = ["PlaySession", "PlayError", "DEFAULT_SEEDS", "DEFAULT_LINEUP", "DEFAULT_TRACK",
           "AUTO_TRACK",
           "UI_MENU", "UI_CHOOSER", "UI_LEVEL", "UI_AWARD",
           "play_one_level", "LevelReport", "FireLog", "default_lineup", "default_target_col",
           "FALLBACK_LINEUPS"]

UI_MENU = 1
UI_CHOOSER = 2
UI_LEVEL = 3
#: "zombies won" (the brain was eaten).  The number is from the community
#: source's GameScenes enum, not read from the exe.
UI_LOST = 4
UI_AWARD = 5

DEFAULT_LINEUP = "3C八炮"
DEFAULT_TRACK = "P4: PP|PP|PP|PP (869|869|869|869)"

#: 传 ``track=AUTO_TRACK`` 让 PlaySession 从 ``data/solutions.json`` 里按阵容挑解。
#: 不设成默认值：挑出来的解**不一定**适合当前出怪（965 条里只有几十条标了
#: 慢速/变速/快速关），所以要由调用方明确选择这个行为。
AUTO_TRACK = "__auto__"


def _auto_track(lineup: Any, scene: Optional[str] = None, spawn: Optional[str] = None):
    """按阵容挑一条解；挑不到就退回 :data:`DEFAULT_TRACK`。

    返回 ``(track_text_or_Track, label)``。逐波式的解会被合成一条整轨道。

    **场地是必要的**：``经典八炮`` 在 PE 和 FE 各有一条，同名不同阵。名字有歧义
    而又没给场地时，宁可退回默认解并在 label 里写明，也不替调用方猜。
    """
    name = lineup if isinstance(lineup, str) else (
        lineup.get("name") if isinstance(lineup, dict) else getattr(lineup, "name", None))
    if scene is None:
        scene = None if isinstance(lineup, str) else (
            lineup.get("scene") if isinstance(lineup, dict) else getattr(lineup, "scene", None))
    try:
        from ..data import solutions_for
        from ..data.solutions_index import build_track
        hits = solutions_for(name, scene, spawn) if name else []
    except Exception:                                            # noqa: BLE001
        hits = []
    if not hits:
        why = "no solution" if scene else "no solution (scene not given; %r may be ambiguous)" % name
        return DEFAULT_TRACK, "default (%s): %s" % (why, DEFAULT_TRACK)
    sol = hits[0]
    label = "%s: %s" % (sol.get("page") or sol.get("source"), sol["raw"][:40])
    try:
        return build_track(sol, keep_unknown=True), label
    except Exception:                                            # noqa: BLE001
        return sol["raw"], label
#: chooser default: first chooser row (peashooter .. chomper) + lily pad;
#: the memory chooser's ``ensure_start_safe`` adds whatever *Let's Rock!*
#: insists on (sun producer / pool plants ...) and trims to the bank size
DEFAULT_SEEDS: Tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6, 16)


class PlayError(BackendError):
    """The orchestrator could not reach / finish the level."""


class PlaySession:
    """See the module doc.  ``game`` is a :class:`pvztools.game.Game`.

    ``chooser``: ``"auto"`` (memory chooser, click fallback), ``"memory"``
    or ``"input"``.  ``backend``: ``"remote"`` (修改器 frame-locked fires) or
    ``"input"`` (键控).  ``run_kw`` go to ``Game.run_track`` (``tolerance_cs``,
    ``late_policy``, ``lead_cs``, ExpandContext overrides ...).

    Test hooks: ``sleep`` / ``clock`` (wall time), ``menu_factory`` /
    ``chooser_factory`` / ``cutscene_factory`` / ``collector_factory``
    replace the default constructors (each receives the game).
    """

    def __init__(self, game: Any, *, lineup: Any = DEFAULT_LINEUP, track: Any = DEFAULT_TRACK,
                 scene: Optional[str] = None, spawn: Optional[str] = None,
                 seeds: Optional[Sequence[Any]] = None, cob_col: Optional[float] = 8,
                 backend: str = "remote", auto_collect: bool = True, foreground: bool = True,
                 chooser: str = "auto", slot_types: Any = None, place: bool = True,
                 dry_run: bool = False, settle_s: float = 0.8, wait_ui_s: float = 20.0,
                 award_wait_s: float = 120.0, finish_level: bool = True,
                 track_label: Optional[str] = None, on_event: Any = None,
                 firing: str = "plan", cob_cycle: float = 869, ignore_zombies: bool = True,
                 tail_timeout_s: float = 600.0, tail_policy: Optional[str] = None, quiet: bool = False,
                 pay: bool = False,
                 sleep: Optional[Callable[[float], None]] = None,
                 clock: Optional[Callable[[], float]] = None,
                 menu_factory: Optional[Callable[[Any], Any]] = None,
                 chooser_factory: Optional[Callable[[Any], Any]] = None,
                 cutscene_factory: Optional[Callable[[Any], Any]] = None,
                 collector_factory: Optional[Callable[[Any], Any]] = None,
                 **run_kw: Any) -> None:
        if backend not in ("remote", "input"):
            raise ValueError("backend must be 'remote' or 'input', got %r" % (backend,))
        if chooser not in ("auto", "memory", "input"):
            raise ValueError("chooser must be 'auto', 'memory' or 'input', got %r" % (chooser,))
        if firing not in ("plan", "strict"):
            raise ValueError("firing must be 'plan' or 'strict', got %r" % (firing,))
        self.game = game
        #: ``"plan"`` -> the :class:`PlannedExecutor` scheduler (track based);
        #: ``"strict"`` -> the fixed-cycle strict-CD firing loop
        #: (:func:`play_one_level`), which ignores zombies and fires every
        #: ``cob_cycle`` cs of game clock (``strict_front`` recipe).
        self.firing = firing
        self.cob_cycle = float(cob_cycle)
        self.ignore_zombies = bool(ignore_zombies)
        self.lineup = lineup
        if track is AUTO_TRACK or track == AUTO_TRACK:
            track, auto_label = _auto_track(lineup, scene=scene, spawn=spawn)
            track_label = track_label or auto_label
        self.track = track
        self.track_label = track_label
        self.seeds = list(seeds) if seeds is not None else list(DEFAULT_SEEDS)
        self.cob_col = None if cob_col is None else float(cob_col)
        self.backend = backend
        #: remote backend: plantings cost sun and start the card's cooldown
        self.pay = bool(pay)
        self.auto_collect = bool(auto_collect)
        self.foreground = bool(foreground)
        self.chooser_mode = chooser
        self.slot_types = slot_types
        self.place = bool(place)
        self.dry_run = bool(dry_run)
        self.settle_s = float(settle_s)
        self.wait_ui_s = float(wait_ui_s)
        self.award_wait_s = float(award_wait_s)
        self.finish_level = bool(finish_level)
        self.on_event = on_event
        self.tail_timeout_s = max(0.0, float(tail_timeout_s or 0.0))
        self.tail_policy = tail_policy
        self.quiet = bool(quiet)
        self.run_kw = dict(run_kw)
        self._sleep = sleep or time.sleep
        self._clock = clock or time.monotonic
        self._menu_factory = menu_factory
        self._chooser_factory = chooser_factory
        self._cutscene_factory = cutscene_factory
        self._collector_factory = collector_factory
        #: phase log: ``{"name", "result", "seconds", ...}`` per phase
        self.steps: List[Dict[str, Any]] = []
        self.notes: List[str] = []
        self.collector: Any = None
        self.report: Any = None
        self.executor: Any = None
        #: tail summary (executor tail + session tail), also ``report.meta["tail"]``
        self.tail: Dict[str, Any] = {}
        self.released: List[str] = []
        self._menu: Any = None
        self._cutscene: Any = None
        #: last cutscene state seen (``report.meta["cutscene"]``)
        self.cutscene_state: Any = None

    # -- helpers ---------------------------------------------------------------------
    def _step(self, name: str, result: Any, t0: Optional[float] = None, **extra: Any) -> Dict[str, Any]:
        d: Dict[str, Any] = {"name": name, "result": result}
        if t0 is not None:
            d["seconds"] = round(self._clock() - t0, 3)
        d.update(extra)
        self.steps.append(d)
        return d

    def ui(self) -> int:
        return int(self.game.ui)

    def wait_ui(self, accept: Any, wait: Optional[float] = None, step: float = 0.1) -> Optional[int]:
        """Poll ``game.ui`` until ``accept(ui)`` (or ``ui in accept``); the ui
        reached, ``None`` on timeout."""
        if not callable(accept):
            wanted = set(int(u) for u in accept)
            accept = lambda u: u in wanted  # noqa: E731
        deadline = self._clock() + (self.wait_ui_s if wait is None else max(0.0, float(wait)))
        while True:
            ui = self.ui()
            if accept(ui):
                return ui
            if self._clock() >= deadline:
                return None
            self._sleep(step)

    def _settled_ui(self) -> int:
        """The ui once it has held for ``settle_s`` (screens pass through
        transient values: a saved game loads as ui 3 before its chooser)."""
        ui = self.ui()
        if self.settle_s <= 0:
            return ui
        deadline = self._clock() + max(self.settle_s * 6, 2.0)
        while self._clock() < deadline:
            self._sleep(self.settle_s)
            nxt = self.ui()
            if nxt == ui:
                return ui
            ui = nxt
        return ui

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

    def _memory_chooser(self) -> Any:
        if self._chooser_factory is not None:
            return self._chooser_factory(self.game)
        from .chooser_mem import MemoryChooser

        g = self.game
        return MemoryChooser(g.session, g.profile, g._executor, g._observer, window=g.window,
                             cutscene=self._cutscene or None)

    def _cutscene_helper(self) -> Any:
        """:class:`~pvztools.control.cutscene.Cutscene` for this game, or
        ``None`` when the build has no cutscene support (then nothing can
        be detected and the chooser is tried as before).  Built once."""
        if self._cutscene is None:
            if self._cutscene_factory is not None:
                try:
                    self._cutscene = self._cutscene_factory(self.game)
                except Exception as exc:  # noqa: BLE001
                    self.notes.append("cutscene helper unavailable: %s" % exc)
                    self._cutscene = False
            elif not getattr(self.game, "remote", False):
                self._cutscene = False
            else:
                try:
                    from .cutscene import Cutscene

                    g = self.game
                    self._cutscene = Cutscene(g.session, g.profile, g._executor, g._observer, window=g.window)
                except Exception as exc:  # noqa: BLE001 -- unsupported build / grant
                    self.notes.append("cutscene helper unavailable: %s" % exc)
                    self._cutscene = False
        return self._cutscene or None

    def _cutscene_report(self, cs: Any) -> Any:
        fn = getattr(cs, "report", None)
        st = _safe(fn) if callable(fn) else None
        if st is not None:
            self.cutscene_state = st
        return st

    def _cutscene_talk_active(self) -> Optional[bool]:
        """The cheap talk signal (``game_ui == 2`` and
        ``mCrazyDaveMessageIndex != -1``) through the window -- memory
        reads only, so it works without the remote grant.  ``None`` when
        the window cannot tell (no such method / unreadable)."""
        win = getattr(self.game, "window", None)
        fn = getattr(win, "cutscene_dialog_active", None)
        if not callable(fn):
            return None
        try:
            return bool(fn())
        except Exception as exc:  # noqa: BLE001 -- unreadable: unknown
            self.notes.append("cutscene signal unreadable: %s" % exc)
            return None

    def _wait_no_cutscene_talk(self, what: str) -> None:
        """Refuse to click while Dave is talking: wait up to ``wait_ui_s``
        for the talk to end (or the ui to leave 2), then raise
        :class:`PlayError` when it is still active.  No-op when the
        signal is unavailable."""
        if not self._cutscene_talk_active():
            return
        t0 = self._clock()
        deadline = t0 + self.wait_ui_s
        while self._clock() < deadline:
            self._sleep(0.2)
            if not self._cutscene_talk_active():
                self._step("cutscene", "talk ended (waited, no clicks)", t0)
                return
        self._step("cutscene", "talk still active: %s refused" % what, t0)
        raise PlayError("戴夫对话进行中（mCrazyDaveMessageIndex != -1），不点击选卡 / 不盲点：%s" % what)

    def _skip_cutscene_dialog(self) -> Optional[Dict[str, Any]]:
        """The cutscene step of ``navigate`` (ui 2): skip a Crazy Dave talk
        and wait until the chooser is ready.  Raises :class:`PlayError`
        (no fallback) when a dialog is still suspected afterwards."""
        cs = self._cutscene_helper()
        if cs is None:
            return None
        t0 = self._clock()
        try:
            cs.state()
        except Exception as exc:  # noqa: BLE001 -- state unreadable (no board / fake): nothing to detect
            self.notes.append("cutscene state unreadable (%s); no dialog handling" % exc)
            self._cutscene = False
            return None
        try:
            steps = cs.skip_dialog()
            ready = cs.wait_ready_for_chooser(self.wait_ui_s)
        except Exception as exc:  # noqa: BLE001 -- CutsceneDialogError / remote failure
            st = self._cutscene_report(cs)
            self._step("cutscene", "failed: %s" % exc, t0, state=st)
            raise PlayError("过场对话处理失败，停止（不盲点）：%s" % exc) from exc
        st = self._cutscene_report(cs)
        step = self._step("cutscene", "skipped %d line(s), chooser %s" % (steps, "ready" if ready else "not ready"),
                          t0, steps=steps, ready=ready, state=st)
        if self.ui() == UI_LEVEL:
            return step
        if not ready or (callable(getattr(cs, "dialog_active", None)) and cs.dialog_active()):
            raise PlayError("疑似仍有戴夫对话 / 选卡界面未就绪，停止（不盲点）：%s"
                            % (st.get("dave_state_name") if isinstance(st, dict) else st))
        return step

    # -- phases ----------------------------------------------------------------------
    def prepare_window(self) -> Dict[str, Any]:
        """Foreground (viewing only) and keep-running guarantee."""
        t0 = self._clock()
        win = self.game.window
        before = win.is_foreground()
        brought: Optional[bool] = None
        if self.foreground and not before:
            try:
                brought = bool(win.bring_to_foreground())
            except Exception as exc:  # noqa: BLE001 -- cosmetic step
                brought = False
                self.notes.append("bring_to_foreground failed: %s" % exc)
        after = win.is_foreground()
        # the game pauses whenever it loses focus (and focus can move at any
        # moment during a long run): keep it ticking with background_running
        # when the patch grant is there, whatever the focus state is now
        state = win.ensure_running(foreground=False)
        if state == "foreground" and not self.dry_run:
            pm = getattr(win, "patches", None)
            if pm is not None and getattr(getattr(win, "safety", None), "allow_patch", False):
                try:
                    pm.enable("background_running")
                    state = "foreground+patched"
                except Exception as exc:  # noqa: BLE001
                    self.notes.append("background_running not enabled: %s" % exc)
        return self._step("window", state, t0, foreground_before=before, foreground_after=after,
                          brought_to_front=brought, background_running=win.background_running())

    def _choose_seeds(self) -> bool:
        """``ui 2`` -> ``ui 3``.  Memory chooser first, click chooser as
        fallback -- except after an error that says a dialog is up
        (``dialog_suspected``): then play stops."""
        picks = list(self.seeds)
        mode = self.chooser_mode
        err: Optional[Exception] = None
        if mode in ("auto", "memory") and self._chooser_factory is None and not getattr(self.game, "remote", False):
            err = PlayError("内存选卡需要 attach(remote=True)")
            if mode == "memory":
                raise err
            self.notes.append("memory chooser needs remote=True; falling back to the click chooser")
        elif mode in ("auto", "memory"):
            try:
                ch = self._memory_chooser()
            except Exception as exc:  # noqa: BLE001 -- unsupported build / grant
                err = exc
                ch = None
            if ch is not None:
                try:
                    ok = ch.select_and_start(picks, wait=self.wait_ui_s)
                except PlayError:
                    raise
                except Exception as exc:  # noqa: BLE001 -- ChooserError / NotSupported
                    if getattr(exc, "dialog_suspected", False):
                        self._step("chooser", "memory failed (dialog suspected): %s" % exc, seeds=picks,
                                   state=self._cutscene_report(self._cutscene) if self._cutscene else None)
                        raise PlayError("选卡时疑似有对话框，停止（不回退点击选卡 / 不盲点）：%s" % exc) from exc
                    if _remote_thread_may_be_inside(exc):
                        self._step("chooser", "memory failed (remote thread may still run): %s" % exc, seeds=picks)
                        raise PlayError("内存选卡远程调用超时 / 线程未结束，停止（不回退点击选卡：注入线程可能仍在选卡界面代码里）：%s"
                                        % exc) from exc
                    if mode == "memory" or not getattr(self.game, "input", False):
                        raise
                    err = exc
                    ok = False
                    self._step("chooser", "memory failed: %s" % exc, seeds=picks)
                else:
                    self._step("chooser", "memory: %s" % ("started" if ok else "not started"),
                               seeds=picks, bank=_safe(ch.bank))
                    if ok:
                        return True
                    raise PlayError("内存选卡后未进入关卡（game_ui=%d）" % self.ui())
            elif mode == "memory":
                raise PlayError("内存选卡不可用：%s" % err)
            self.notes.append("memory chooser unavailable (%s); falling back to the click chooser" % err)
        if not getattr(self.game, "input", False):
            raise PlayError("选卡需要内存选卡（GOTY 1096 + --remote）或窗口输入（attach(input=True)）：%s" % (err or "input 未授权"))
        ch = self.game.chooser
        self._wait_no_cutscene_talk("点击选卡")
        ok = self._click_select_and_start(ch, picks)
        self._step("chooser", "input: %s" % ("started" if ok else "not started"), seeds=picks)
        if not ok:
            raise PlayError("点击选卡后未进入关卡（game_ui=%d）" % self.ui())
        return True

    def _click_select_and_start(self, ch: Any, picks: List[Any]) -> bool:
        """The click chooser's ``select_and_start`` but with
        ``start(retry=False)``: play never lets the chooser close a
        dialog automatically (Escape / clicks).  Falls back to
        ``select_and_start`` for choosers without the step methods."""
        names = ("_require_chooser", "bank_size", "fill_types", "clear_bank", "pick", "bank_types", "start")
        if not all(callable(getattr(ch, n, None)) for n in names):
            return bool(ch.select_and_start(picks, wait=self.wait_ui_s))
        ch._require_chooser("选卡并开始")
        self._wait_no_cutscene_talk("点击选卡")   # checked again right before the first click
        ids = ch.fill_types(picks, ch.bank_size())
        ch.clear_bank()
        ch.pick(ids)
        have = ch.bank_types()
        missing = [pid for pid in ids if pid not in have]
        if missing:
            raise PlayError("选卡后卡槽缺少 %s（现有 %s）：卡未解锁或点击未命中" % (missing, have))
        return bool(ch.start(wait=self.wait_ui_s, retry=False))

    def navigate(self) -> int:
        """Drive the ui to 3 (in a level) from 5 / 1 / 2; returns the ui.
        On ui 2 the cutscene step (:meth:`_skip_cutscene_dialog`) runs
        before any chooser action."""
        t0 = self._clock()
        seen: List[int] = []
        if self.dry_run and self.ui() != UI_LEVEL:
            raise PlayError("dry-run 需要已在关卡中（不会选卡 / 布阵）；现在 game_ui=%d" % self.ui())
        for _ in range(8):
            ui = self._settled_ui()
            seen.append(ui)
            if ui == UI_LEVEL:
                break
            if ui == UI_AWARD:
                new = self.menu.award_continue(wait=self.wait_ui_s)
                self._step("award_continue", new)
                if new is None:
                    raise PlayError("奖励界面继续后 game_ui 仍为 5")
                continue
            if ui == UI_MENU:
                new = self.menu.start_adventure(wait=self.wait_ui_s)
                self._step("start_adventure", new)
                if new is None:
                    raise PlayError("主菜单开始冒险后 game_ui 未变（仍为 1）")
                continue
            if ui == UI_CHOOSER:
                self._skip_cutscene_dialog()
                if self.ui() == UI_LEVEL:
                    continue
                self._choose_seeds()
                if self.wait_ui((UI_LEVEL,)) is None:
                    raise PlayError("选卡后等待进入关卡超时（game_ui=%d）" % self.ui())
                continue
            raise PlayError("play 无法从当前界面继续（game_ui=%d）" % ui)
        self._step("navigate", "ui=%d" % self.ui(), t0, path=seen)
        return self.ui()

    def setup_level(self) -> None:
        t0 = self._clock()
        g = self.game
        if self.place and self.lineup is not None and not self.dry_run:
            res = g.place_lineup(self.lineup, clear=True)
            self._step("place_lineup", str(self.lineup), t0, detail=_safe(lambda: repr(res)))
        else:
            self._step("place_lineup", "skipped", t0)
        if self.slot_types and not self.dry_run:
            out = g.set_seed_slots(self.slot_types)
            self._step("seed_slots", out)

    def _make_collector(self) -> Any:
        if not self.auto_collect or self.dry_run:
            return None
        if self._collector_factory is not None:
            return self._collector_factory(self.game)
        if not getattr(self.game, "remote", False):
            self.notes.append("auto-collect needs remote=True; disabled")
            return None
        from .autocollect import AutoCollector

        g = self.game
        return AutoCollector(g.actions, g._observer, g.profile)

    def _meta(self) -> Dict[str, Any]:
        g = self.game
        meta: Dict[str, Any] = {
            "lineup": None if self.lineup is None else str(self.lineup),
            "track": self.track_label or _track_label(self.track),
            "cob_col": self.cob_col,
            "backend": self.backend,
            "auto_collect": self.auto_collect,
            "version": _safe(lambda: g.version),
            "profile": _safe(lambda: getattr(g.profile, "id", None)),
        }
        try:
            from ..schema.enums import Scene

            b = g.board
            meta["scene"] = Scene(int(b.scene)).code
            meta["waves"] = int(b.total_waves)
            meta["level"] = _safe(lambda: g.level)
        except Exception:  # noqa: BLE001 -- not in a level (dry run on a menu)
            pass
        return meta

    _EXECUTOR_KW = ("tolerance_cs", "late_policy", "lead_cs", "cd_wait_max_cs")

    def _build_executor(self, kw: Dict[str, Any]) -> Any:
        """A :class:`PlannedExecutor` over the live game (what
        ``Game.run_track`` does, but the instance is kept: tail + release).
        ``None`` when the game does not expose the parts (fakes / dry run)."""
        g = self.game
        if self.dry_run or not all(callable(getattr(g, n, None)) for n in ("plan_track", "backend")) \
                or getattr(g, "game_clock", None) is None:
            return None
        if "run_track" in getattr(g, "__dict__", {}):
            return None  # run_track replaced on the instance (custom driver / test double): honour it
        from .executor.scheduler import PlannedExecutor

        ex_kw: Dict[str, Any] = {n: kw.pop(n) for n in self._EXECUTOR_KW if n in kw}
        plan = g.plan_track(self.track, **kw)
        be = g.backend(self.backend, pay=True) if self.pay else g.backend(self.backend)
        ex = PlannedExecutor(g.game_clock, be, plan, collector=self.collector,
                             tail_timeout_s=self.tail_timeout_s, tail_policy=self.tail_policy, **ex_kw)
        if self.on_event is not None:
            ex.on_event(self.on_event)
        return ex

    def execute(self) -> Any:
        t0 = self._clock()
        self.collector = self._make_collector()
        if self.firing == "strict":
            return self._execute_strict(t0)
        kw = dict(self.run_kw)
        if self.cob_col is not None:
            kw["default_cob_col"] = self.cob_col
        self.executor = self._build_executor(kw)
        if self.executor is not None:
            report = self.executor.run()
        else:
            if self.pay:
                kw["pay"] = True
            report = self.game.run_track(self.track, backend=self.backend, dry_run=self.dry_run,
                                         on_event=self.on_event, collector=self.collector, **kw)
        self._step("execute", getattr(report, "stop_reason", None), t0)
        self.report = report
        return report

    def _execute_strict(self, t0: float) -> Any:
        """The strict fixed-cycle firing loop (``firing='strict'``): fire every
        pair of cannons every :attr:`cob_cycle` cs, ignoring zombies
        (:func:`_strict_fire_loop`), collecting on every poll.  Wrapped in an
        :class:`ExecutionReport` so the rest of :class:`PlaySession` (tail,
        award, meta, release) works unchanged."""
        from .executor.report import ExecutionReport

        tcol = int(self.cob_col) if self.cob_col is not None else None
        log = _strict_fire_loop(self.game, cycle=self.cob_cycle, target_col=tcol,
                                collector=self.collector, sleep=self._sleep, clock=self._clock,
                                on_event=self.on_event, deadline_s=self.tail_timeout_s,
                                ignore_zombies=self.ignore_zombies)
        rep = ExecutionReport(mode="键控", backend=self.backend, plan_actions=log.count)
        rep.rows = log.to_rows()
        rep.stop_reason = "level complete" if log.stop_reason == "level_complete" else (log.stop_reason or "")
        if self.collector is not None:
            rep.collected = _collector_summary(self.collector)
        self._step("execute", rep.stop_reason, t0, fires=log.count)
        self.report = rep
        return rep

    def _collected(self) -> Tuple[int, int]:
        """``(collected, level_awards)`` from the collector stats (0, 0 without)."""
        st = getattr(self.collector, "stats", None)
        fn = getattr(st, "summary", None)
        try:
            d = dict(fn()) if callable(fn) else {}
        except Exception:  # noqa: BLE001
            d = {}
        return int(d.get("collected", 0) or 0), int(d.get("level_awards", 0) or 0)

    def _collector_tick(self) -> None:
        col = self.collector
        if col is None:
            return
        try:
            col.tick(None)
        except Exception as exc:  # noqa: BLE001 -- one failed call must not end the tail
            self.notes.append("collector tick failed in tail: %s" % exc)

    def finish(self, report: Any) -> Optional[int]:
        """Session tail: keep the collector ticking while ``ui == 3`` (the
        level-end award coin), then on ``ui 5`` call ``award_continue`` once.
        A failed continue (including a remote-call timeout that keeps the
        game frozen) is recorded in ``tail["award_continue"]`` and the
        release in :meth:`run` unfreezes the game; nothing is retried."""
        tail: Dict[str, Any] = dict(getattr(self.executor, "tail", None) or {})
        self.tail = tail
        if not self.finish_level or self.dry_run:
            return None
        t0 = self._clock()
        c0, a0 = self._collected()
        deadline = t0 + self.award_wait_s
        ticks = 0
        ui = self.ui()
        while ui == UI_LEVEL and self._clock() < deadline:
            self._collector_tick()
            ticks += 1
            self._sleep(0.1)
            ui = self.ui()
        c1, a1 = self._collected()
        tail.update({"session_seconds": round(self._clock() - t0, 3), "session_ticks": ticks,
                     "session_collected": c1 - c0, "award_item_collected": (a1 - a0) > 0,
                     "level_awards": a1, "ui_after": ui,
                     "level_ended": ui != UI_LEVEL})
        if ui == UI_LEVEL:
            tail["award_continue"] = "not called (level still running after %.0fs)" % self.award_wait_s
            self._step("tail", "ui=3 (level not complete)", t0, **_tail_brief(tail))
            return ui
        if ui != UI_AWARD:
            tail["award_continue"] = "not needed (ui=%d)" % ui
            self._step("tail", "ui=%d" % ui, t0, **_tail_brief(tail))
            return ui
        self._step("tail", "ui=5", t0, **_tail_brief(tail))
        t1 = self._clock()
        try:
            new = self.menu.award_continue(wait=self.wait_ui_s)
        except Exception as exc:  # noqa: BLE001 -- report only, never retry
            blocked = bool(getattr(exc, "main_loop_blocked", False))
            tail["award_continue"] = "failed: %s" % exc
            tail["award_continue_frozen"] = blocked
            self._step("award_continue", "failed: %s" % exc, t1, main_loop_blocked=blocked)
            return UI_AWARD
        tail["award_continue"] = "ui=%s" % new if new is not None else "timeout (ui still 5)"
        self._step("award_continue", new, t1)
        return new

    def release(self) -> List[str]:
        """Disable every patch play / the executor enabled (``main_loop_block``
        left on by a timed-out remote call, ``background_running``).  Safe
        to call more than once; returns the names disabled now."""
        done: List[str] = []
        ex = self.executor
        if ex is not None and callable(getattr(ex, "release", None)):
            try:
                ex.release(keep=())
            except Exception as exc:  # noqa: BLE001
                self.notes.append("executor.release failed: %s" % exc)
            # the executor also releases at the end of its own run(): report those too
            done.extend(n for n in getattr(ex, "released", ()) if n not in self.released)
        if not self.dry_run:
            pms = []
            for obj in (getattr(self.game, "window", None), self.game):
                pm = getattr(obj, "patches", None) or getattr(obj, "_patches", None)
                if pm is not None and callable(getattr(pm, "disable", None)) and pm not in pms:
                    pms.append(pm)
            for pm in pms:
                for name in list(getattr(pm, "enabled", ()) or ()):
                    try:
                        pm.disable(name)
                        done.append(name)
                    except Exception as exc:  # noqa: BLE001
                        self.notes.append("patch %s not released: %s" % (name, exc))
        self.released.extend(done)
        return done

    def _finish_line(self, report: Any, error: Optional[BaseException] = None) -> str:
        t = self.tail or {}
        col, awards = self._collected()
        parts = ["play finished:" if error is None else "play aborted (%s):" % type(error).__name__,
                 "stop=%s" % getattr(report, "stop_reason", None if error is None else str(error)[:80]),
                 "ui=%s" % _safe(self.ui)]
        if t:
            parts.append("tail=%.1fs+%.1fs" % (float(t.get("seconds", 0) or 0), float(t.get("session_seconds", 0) or 0)))
        parts.append("collected=%d" % col)
        parts.append("award_item=%s" % ("yes" if awards else "no"))
        if "award_continue" in t:
            parts.append("award_continue=%s" % t["award_continue"])
        parts.append("patches_released=%s" % (",".join(self.released) if self.released else "none"))
        return " ".join(parts)

    def run(self) -> Any:
        """All phases; returns the :class:`ExecutionReport`.  Whatever
        happens, :meth:`release` runs and one ``play finished`` line is
        printed (unless ``quiet``)."""
        t0 = self._clock()
        report: Any = None
        error: Optional[BaseException] = None
        try:
            try:
                self.prepare_window()
                ui = self.navigate()
                if ui != UI_LEVEL:
                    raise PlayError("未能进入关卡（game_ui=%d）" % ui)
                self.setup_level()
                report = self.execute()
            except PlayError as exc:
                exc.args = (self.describe_steps(str(exc)),)
                raise
            except Exception as exc:  # noqa: BLE001 -- keep the phase log with the error
                err = PlayError(self.describe_steps("%s: %s" % (type(exc).__name__, exc)))
                err.__cause__ = exc
                raise err
            try:
                self.finish(report)
            finally:
                meta = self._meta()
                meta["steps"] = list(self.steps)
                meta["notes"] = list(self.notes)
                meta["play_seconds"] = round(self._clock() - t0, 3)
                if self.cutscene_state is not None:
                    meta["cutscene"] = self.cutscene_state
                if self.tail:
                    meta["tail"] = dict(self.tail)
                try:
                    report.meta.update(meta)
                except AttributeError:
                    pass
        except BaseException as exc:  # noqa: BLE001 -- re-raised after the release
            error = exc
            raise
        finally:
            self.release()
            if report is not None:
                try:
                    report.meta["patches_released"] = list(self.released)
                    if self.tail:
                        report.meta["tail"] = dict(self.tail)
                except (AttributeError, TypeError):
                    pass
            if not self.quiet:
                print(self._finish_line(report, error), flush=True)
        return report

    def describe_steps(self, head: str = "") -> str:
        """``head`` followed by one ``name=result`` per phase (error messages)."""
        parts = ["%s=%s" % (st.get("name"), st.get("result")) for st in self.steps]
        tail = " | steps: " + "; ".join(parts) if parts else ""
        if self.notes:
            tail += " | notes: " + "; ".join(self.notes)
        return head + tail

    def __repr__(self) -> str:
        return "PlaySession(lineup=%r, backend=%s, steps=%d)" % (self.lineup, self.backend, len(self.steps))


def _track_label(track: Any) -> str:
    """A short name for a track: text as given, a Track's name / rhythm +
    wave summary otherwise."""
    if isinstance(track, str):
        return track
    name = getattr(track, "name", None) or (getattr(track, "meta", None) or {}).get("name")
    if name:
        return str(name)
    waves = getattr(track, "waves", None)
    if waves is not None:
        rhythm = getattr(track, "rhythm", None)
        raws = [getattr(w, "raw", None) or "?" for w in waves]
        label = "|".join(raws)
        if rhythm is not None and getattr(rhythm, "family", None):
            label = "%s%s: %s" % (rhythm.family, getattr(rhythm, "param", "") or "", label)
        return label or type(track).__name__
    return type(track).__name__


def _tail_brief(tail: Dict[str, Any]) -> Dict[str, Any]:
    keys = ("seconds", "reason", "waves", "fired_groups", "missed", "collected", "session_seconds",
            "session_collected", "award_item_collected")
    return {k: tail[k] for k in keys if k in tail}


def _remote_thread_may_be_inside(exc: BaseException) -> bool:
    """True for a remote-call failure after which the injected thread may
    still be executing game code (timeout / ``thread_running``) -- or any
    :class:`~pvztools.control.remote.RemoteCallError` at all: after one the
    main loop was force-released and the screen state is unknown, so no
    clicks may follow."""
    if getattr(exc, "thread_running", False):
        return True
    try:
        from .remote import RemoteCallError, RemoteCallTimeout
    except Exception:  # noqa: BLE001
        return False
    return isinstance(exc, (RemoteCallError, RemoteCallTimeout))


def _safe(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return None


# ===========================================================================
# Strict fixed-cycle level runner (the ``strict_front`` recipe, promoted from
# an ad-hoc script into the codebase as the default level runner).
# ===========================================================================

#: Scene-default八炮 lineups when :mod:`pvztools.control.lineups_default` is
#: unavailable (each has 8 cob cannons); scene codes DE/NE/PE/FE/RE/ME.
FALLBACK_LINEUPS: Dict[str, str] = {
    "PE": "3C八炮", "DE": "神之八炮", "NE": "美学八炮",
    "FE": "经典八炮", "RE": "方块八炮", "ME": "对称八炮",
}


def default_lineup(scene: str) -> Optional[str]:
    """The scene's default八炮 lineup name.  Delegates to
    :func:`pvztools.control.lineups_default.default_lineup` when that module
    (written alongside this one) is present, else :data:`FALLBACK_LINEUPS`."""
    try:
        from .lineups_default import default_lineup as _dl

        val = _dl(scene)
        if val:
            return val
    except Exception:  # noqa: BLE001 -- module not present yet / different shape
        pass
    return FALLBACK_LINEUPS.get(scene)


def default_target_col(scene: str) -> int:
    """The cob landing column for a scene (``lineups_default.target_col`` when
    available, else 8 -- the 3C八炮 landing column)."""
    try:
        from .lineups_default import target_col as _tc

        val = _tc(scene)
        if val:
            return int(val)
    except Exception:  # noqa: BLE001
        pass
    return 8


def _adventure_level(game: Any) -> Optional[int]:
    try:
        from .levels import adventure_level

        return int(adventure_level(game))
    except Exception:  # noqa: BLE001 -- module not present / not in a level
        try:
            return int(game.level)
        except Exception:  # noqa: BLE001
            return None


def _make_collector(game: Any) -> Any:
    """An :class:`~pvztools.control.autocollect.AutoCollector` over the live
    game (``None`` without remote)."""
    if not getattr(game, "remote", False):
        return None
    from .autocollect import AutoCollector

    return AutoCollector(game.actions, game._observer, game.profile)


def _collector_summary(collector: Any) -> Dict[str, Any]:
    if collector is None:
        return {}
    st = getattr(collector, "stats", None)
    fn = getattr(st, "summary", None)
    try:
        return dict(fn()) if callable(fn) else {}
    except Exception:  # noqa: BLE001
        return {}


@dataclass
class _Fire:
    """One frame-locked pair fire: the planned tick, the true fire ticks read
    back from the game (``FireResult.fired_tick``) and their deltas."""
    k: int
    target: int
    fired: List[Optional[int]]
    deltas: List[int]
    wave: int = 0


@dataclass
class FireLog:
    """What :func:`_strict_fire_loop` did: the pairs it drove and every fire."""
    scene: str = ""
    target_col: int = 8
    pairs: List[Any] = field(default_factory=list)
    fires: List[_Fire] = field(default_factory=list)
    stop_reason: str = ""
    #: cannon cells ``(row, col)`` that disappeared during the level (eaten,
    #: crushed), in the order the loop noticed
    lost: List[Any] = field(default_factory=list)
    #: how many times the lineup was put back on a wiped lawn (Vasebreaker boards)
    restages: int = 0
    #: fires that were aimed at a zombie past the blast zone instead of the fixed cells
    leak_shots: int = 0

    @property
    def count(self) -> int:
        return len(self.fires)

    @property
    def deltas(self) -> List[int]:
        out: List[int] = []
        for f in self.fires:
            out.extend(f.deltas)
        return out

    @property
    def mean_abs_delta(self) -> Optional[float]:
        ds = [abs(int(d)) for d in self.deltas]
        return (sum(ds) / len(ds)) if ds else None

    def to_rows(self) -> List[Any]:
        from .executor.report import ActionRow

        rows: List[Any] = []
        for f in self.fires:
            fired = f.fired[0] if f.fired else None
            d = f.deltas[0] if f.deltas else None
            rows.append(ActionRow(wave=int(f.wave), symbol="P", kind="cob", planned_cs=int(f.target),
                                  observed_cs=fired, fired_cs=fired, delta=d, status="ok"))
        return rows


@dataclass
class LevelReport:
    """One level played by :func:`play_one_level` (see :mod:`pvztools.control.campaign`).

    ``result`` is ``"level_complete"`` on success, else the stop reason
    (``"not_in_level"``, ``"place_failed: ..."``, ``"timeout"``, ``skipped:
    ...`` from the campaign, ...).
    """
    scene: str = ""
    lineup: Optional[str] = None
    level: Optional[int] = None
    waves: int = 0
    fires: int = 0
    mean_abs_delta: Optional[float] = None
    collected: int = 0
    sun: int = 0
    result: str = ""
    placed_lineup: bool = False
    detail: Dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.result == "level_complete"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "scene": self.scene, "lineup": self.lineup, "level": self.level, "waves": self.waves,
            "fires": self.fires, "mean_abs_delta": self.mean_abs_delta, "collected": self.collected,
            "sun": self.sun, "result": self.result, "placed_lineup": self.placed_lineup,
            "detail": dict(self.detail),
        }

    def to_row(self) -> str:
        """One Markdown table row (see :meth:`CampaignReport.to_markdown`)."""
        mad = "-" if self.mean_abs_delta is None else "%.1f" % self.mean_abs_delta
        return "| %s | %s | %s | %s | %d | %s | %d | %s |" % (
            "-" if self.level is None else self.level, self.scene, self.lineup or "-", self.waves,
            self.fires, mad, self.collected, self.result)


def _strict_fire_loop(game: Any, *, cycle: float, target_col: Optional[int] = None,
                      collector: Any = None, sleep: Optional[Callable[[float], None]] = None,
                      clock: Optional[Callable[[], float]] = None, on_event: Any = None,
                      deadline_s: float = 600.0, ignore_zombies: bool = True,
                      restage: Optional[Callable[[], bool]] = None,
                      aim_leaks: bool = False, hold_without_cannons: bool = False) -> FireLog:
    """Strict CD-cycle firing (the ``strict_front`` recipe): once the first
    pair is ready, fire one pair every ``cycle`` cs of game clock, rotating the
    pairs, **ignoring waves / zombies**.  Cannons are paired from the live
    board (symmetric八炮 lineups: chunk by column then row); each fire is
    frame-locked (``fire_cobs(..., at_tick=target)``) so the true fire tick is
    read back and the delta recorded.  Auto-collects on every poll.  Returns
    when ``game.ui`` leaves 3 (or the board reports ``level_complete``)."""
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    from ..schema.enums import Scene

    obs = game._observer

    def ui() -> int:
        return int(game.ui)

    def board() -> Any:
        return obs.board()

    b = board()
    scene = Scene(int(b.scene)).code
    log = FireLog(scene=scene)
    tcol = int(target_col) if target_col is not None else default_target_col(scene)
    log.target_col = tcol
    six_rows = Scene.from_code(scene).rows == 6
    bottom_row = 5 if six_rows else 4

    def cobs_by_cell() -> Dict[Tuple[int, int], Any]:
        return {(c.row, c.col): c for c in game.cobs}

    def make_pairs(cells: Any) -> List[Tuple[Tuple[int, int], Tuple[int, int]]]:
        cl = sorted(cells, key=lambda rc: (rc[1], rc[0]))
        n = min(8, len(cl))
        return [(cl[i], cl[i + 1]) for i in range(0, n - 1, 2)]

    pairs = make_pairs(cobs_by_cell().keys())
    log.pairs = list(pairs)
    if not pairs and not hold_without_cannons:
        log.stop_reason = "no cannons"
        return log
    # ``hold_without_cannons``: the plan for this level has no cannons at all
    # (the Gloom-shroom carpet); stay in the loop, collect, and report how the
    # level ends
    tg = ((2, tcol), (bottom_row, tcol))          # every pair fires at the same two cells

    def pair_ready(k: int) -> bool:
        cb = cobs_by_cell()
        return all((rc in cb) and cb[rc].ready for rc in pairs[k])

    def poll() -> None:
        if collector is not None:
            try:
                collector.tick()
            except Exception:  # noqa: BLE001 -- one failed collect must not end the loop
                pass

    t_start = clock()
    # T0 = when pair 0 becomes ready
    while pairs and not pair_ready(0):
        poll()
        sleep(0.02)
        if ui() != UI_LEVEL:
            log.stop_reason = "level ended before first fire"
            return log
        if clock() - t_start > deadline_s:
            log.stop_reason = "timeout waiting for first pair"
            return log
    T0 = int(board().clock) + 5
    k = 0
    rearm = False                 # after a restage: restart the schedule once a pair is ready
    last_restage = -1e18
    full_pairs = len(pairs)       # the pair count ``cycle`` was chosen for
    next_at: float = T0           # game tick the next pair is due at
    last_fire: Optional[int] = None
    rows_n = 6 if six_rows else 5

    def spacing() -> float:
        # ``cycle`` is one cannon reload split over ``full_pairs`` pairs.  With
        # fewer pairs the same split leaves bursts and then a long hole (live
        # 2026-12-09, Adventure 5-1: three pairs, 17 s without a shell in the
        # final wave), so stretch it to keep the shells evenly spaced.
        return float(cycle) * full_pairs / max(1, len(pairs))

    while True:
        poll()
        cur = ui()
        if cur != UI_LEVEL:
            # leaving the level is a win unless it left for the "zombies won"
            # screen: a lost level must not be reported as cleared
            log.stop_reason = "level_lost" if cur == UI_LOST else "level_complete"
            break
        b = board()
        if getattr(b, "level_complete", False):
            log.stop_reason = "level_complete"
            break
        if clock() - t_start > deadline_s:
            log.stop_reason = "timeout"
            break
        cb = cobs_by_cell()
        gone = [rc for p in pairs for rc in p if rc not in cb]
        if gone:
            # A cannon was eaten / crushed.  Waiting for its pair would stall
            # every later fire (seen live 2026-12-09 on Adventure 3-10: two
            # fires, then nothing for the rest of the level).  Pair up the
            # cannons that are still there and carry on with those.
            log.lost.extend(gone)
            pairs = make_pairs(cb.keys())
            if pairs and last_fire is not None:
                next_at = last_fire + spacing()
            if on_event is not None:
                on_event({"event": "cannon_lost", "cells": gone, "pairs_left": len(pairs),
                          "clock": int(b.clock), "wave": int(getattr(b, "wave", 0) or 0)})
        if not pairs:
            # Nothing left to fire.  Usually that means: keep collecting until
            # the level ends by itself (the other plants may still win it) or
            # the deadline.  Vasebreaker is different: a level is several
            # boards, and when one is cleared the game wipes the lawn and sets
            # up new vases (seen live 2026-12-09 on Adventure 4-5: every
            # cannon "lost" at once, then nothing happened).  ``restage`` puts
            # the lineup back and opens the new vases; it is asked at most
            # once a second and says whether it did anything.
            if restage is not None and clock() - last_restage >= 1.0:
                last_restage = clock()
                try:
                    did = bool(restage())
                except Exception:  # noqa: BLE001 -- a failed restage must not end the loop
                    did = False
                if did:
                    pairs = make_pairs(cobs_by_cell().keys())
                    rearm = True
                    log.restages += 1
                    if on_event is not None:
                        on_event({"event": "restage", "pairs": len(pairs), "clock": int(b.clock)})
            sleep(0.05)
            continue
        if rearm:
            # fresh cannons: the schedule restarts when the first pair is ready
            if not all(cb[rc].ready for rc in pairs[0]):
                sleep(0.02)
                continue
            T0 = int(b.clock) + 5
            k = 0
            rearm = False
            full_pairs = len(pairs)
            next_at = T0
            last_fire = None
        target = next_at
        kk = k % len(pairs)
        if not all(cb[rc].ready for rc in pairs[kk]):
            sleep(0.01)
            continue
        if int(b.clock) < target - 30:
            sleep(0.004)
            continue
        pair = pairs[kk]
        aim = _leak_targets(game, tg, rows_n, tcol) if aim_leaks else tg
        try:
            res = game.actions.fire_cobs([(pair[0], aim[0]), (pair[1], aim[1])], at_tick=int(target))
        except Exception as exc:  # noqa: BLE001 -- record and stop, never crash the campaign
            log.stop_reason = "fire error: %s" % exc
            if on_event is not None:
                on_event({"event": "error", "error": str(exc)})
            break
        fired = [getattr(r, "fired_tick", None) for r in res]
        deltas = [int(f - target) for f in fired if f is not None]
        log.fires.append(_Fire(k=k, target=int(target), fired=fired, deltas=deltas,
                               wave=int(getattr(b, "wave", 0) or 0)))
        ev = {"event": "fire", "k": k, "pair": pair, "target": int(target),
              "fired": fired, "deltas": deltas, "wave": int(getattr(b, "wave", 0) or 0)}
        if tuple(aim) != tuple(tg):
            log.leak_shots += 1
            ev["aim"] = [list(a) for a in aim]
        if on_event is not None:
            on_event(ev)
        k += 1
        last_fire = int(target)
        next_at = last_fire + spacing()
    return log


#: What :func:`play_one_level` reports as the lineup of a ``brute`` level.
BRUTE_NAME = "出怪即杀"

#: ``brute``: the wave countdown is cut to this many cs whenever it is longer
#: (:meth:`pvztools.game.GameCheats.hurry_wave` says why it is not lower).
BRUTE_COUNTDOWN = 10


@dataclass
class BruteLog:
    """What :func:`_brute_loop` did."""
    stop_reason: str = ""
    kills: int = 0                # zombies marked dying
    passes: int = 0               # kill passes that hit at least one zombie
    hurries: int = 0              # times the wave countdown was cut short
    vases_opened: int = 0
    vase_boards: int = 0
    errors: int = 0
    note: str = ""


def _own_spawn_timer(game: Any) -> bool:
    """Levels where the wave countdown is not the plain "next wave" timer, so
    ``brute`` leaves it alone: Whack a Zombie (2-5) spawns from its own
    routine and wants the countdown at zero before it hands out the award,
    Vasebreaker (4-5) has no waves, the final boss (5-10) is one zombie.
    Anything that is not Adventure counts too -- unknown rules, hands off."""
    try:
        from .levels import (ADVENTURE_FINAL_BOSS_LEVEL, ADVENTURE_VASEBREAKER_LEVEL,
                             ADVENTURE_WHACK_LEVEL)

        if int(game.mode) != 0:
            return True
    except Exception:  # noqa: BLE001 -- cannot tell: hands off
        return True
    return _adventure_level(game) in (ADVENTURE_WHACK_LEVEL, ADVENTURE_VASEBREAKER_LEVEL,
                                      ADVENTURE_FINAL_BOSS_LEVEL)


def _brute_loop(game: Any, *, collector: Any = None, sleep: Optional[Callable[[float], None]] = None,
                clock: Optional[Callable[[], float]] = None, on_event: Any = None,
                deadline_s: float = 600.0, hurry: bool = True, poll_s: float = 0.1) -> BruteLog:
    """Clear a level without playing it: every ``poll_s`` mark every zombie on
    the board as dying (:meth:`GameCheats.kill_zombies`), collect what drops,
    and -- on ordinary wave levels -- cut the wait for the next wave short.

    Why the level still ends the ordinary way (GOTY 1096 exe, read
    2026-12-09): the mark is zombie phase 3, "run over by a mower";
    ``Zombie::Update`` 0x53F850 sends that phase to 0x548A50, which with no
    mower animation attached calls the zombie's own death (0x544FB0) and loot
    (0x544C20) routines on the next tick, for every zombie type.  Both ask
    ``Zombie::TrySpawnLevelAward`` 0x544900, so when the last wave is out and
    nothing is left alive the award drops exactly as it does after a fight.
    Killing a bungee also kills the zombie it is carrying; killing Zomboss
    counts as beating him (the same test, with his own branch).

    Vases are opened as they appear, so the three boards of Adventure 4-5 are
    cleared too.  Returns when ``game.ui`` leaves 3 or the board reports
    ``level_complete``."""
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    obs = game._observer
    log = BruteLog()
    cheats = getattr(game, "cheats", None)
    kill = getattr(cheats, "kill_zombies", None)
    if not callable(kill):
        log.stop_reason = "no kill_zombies on this game object"
        return log
    hurry_fn = getattr(cheats, "hurry_wave", None)
    hurry = bool(hurry) and callable(hurry_fn) and not _own_spawn_timer(game)

    def emit(ev: Dict[str, Any]) -> None:
        if on_event is not None:
            on_event(ev)

    t_start = clock()
    last_vases = -1e18
    failed = 0                    # kill passes in a row that raised
    while True:
        if collector is not None:
            try:
                collector.tick()
            except Exception:  # noqa: BLE001 -- one failed collect must not end the loop
                pass
        cur = int(game.ui)
        if cur != UI_LEVEL:
            log.stop_reason = "level_lost" if cur == UI_LOST else "level_complete"
            break
        b = obs.board()
        if getattr(b, "level_complete", False):
            log.stop_reason = "level_complete"
            break
        if clock() - t_start > deadline_s:
            log.stop_reason = "timeout"
            break
        if clock() - last_vases >= 1.0:
            last_vases = clock()
            n, note = _open_vases(game)
            if n:
                log.vases_opened += n
                log.vase_boards += 1
                emit({"event": "vases", "opened": n, "board": log.vase_boards})
            if note:
                log.note = note
        try:
            n = int(kill() or 0)
            failed = 0
        except Exception as exc:  # noqa: BLE001 -- e.g. the ui left 3 between the check and the write
            n = 0
            failed += 1
            log.errors += 1
            log.note = "kill_zombies: %s" % exc
            if failed >= 50:
                # five seconds of nothing but errors: say so instead of idling to the deadline
                log.stop_reason = "kill error: %s" % exc
                break
        if n:
            log.kills += n
            log.passes += 1
            emit({"event": "kill", "n": n, "wave": int(getattr(b, "wave", 0) or 0),
                  "clock": int(getattr(b, "clock", 0) or 0)})
        if hurry:
            try:
                if hurry_fn(BRUTE_COUNTDOWN):
                    log.hurries += 1
            except Exception as exc:  # noqa: BLE001 -- the level still ends without it, only slower
                log.errors += 1
                log.note = "hurry_wave: %s" % exc
        sleep(poll_s)
    return log


def play_one_level(game: Any, *, lineup: Any = None, cycle: float = 869,
                   target_col: Optional[int] = None, collect: bool = True,
                   foreground: bool = True, on_event: Any = None,
                   sleep: Optional[Callable[[float], None]] = None,
                   clock: Optional[Callable[[], float]] = None, place: bool = True,
                   collector_factory: Optional[Callable[[Any], Any]] = None,
                   wait_ui_s: float = 600.0, quiet: bool = True,
                   reinforce: bool = False, aim_leaks: bool = False,
                   brute: bool = False) -> LevelReport:
    """Play one level with the strict fixed-cycle cob loop -- the default
    level runner used by :class:`pvztools.control.campaign.Campaign`.

    ``reinforce`` lets the runner adapt a bare roof lineup it has just placed
    (:func:`_reinforce_lineup`); leave it off for a lineup the caller chose.
    ``aim_leaks`` lands a shell on a zombie that got past the blast zone
    instead of on the fixed cell (:func:`_leak_targets`).

    ``brute`` does not play the level at all: nothing is planted or fired,
    every zombie is marked dying the moment it shows up and the wait between
    waves is cut short (:func:`_brute_loop`).  For getting a save past levels,
    not for anything that is recorded as play.

    Steps (the ``strict_front`` recipe, DESIGN §6.3):

    1. **safe-foreground** (viewing only, fullscreen-safe):
       :meth:`GameWindow.bring_to_foreground` (``SW_RESTORE`` +
       ``SetForegroundWindow``);
    2. wait for ``game.ui == 3``;
    3. place the scene-default八炮 lineup (``lineup`` overrides
       :func:`default_lineup`) when the board has fewer than 8 cob cannons;
    4. pair cannons from the live board and fire each pair frame-locked at
       ``T0 + k*cycle`` (:func:`_strict_fire_loop`), **ignoring zombies**;
    5. auto-collect on every poll;
    6. return a :class:`LevelReport` when ``game.ui`` leaves 3
       (``result == "level_complete"``).

    Menu navigation and the award screen are the campaign's job, not this
    function's.
    """
    _sleep = sleep or time.sleep
    _clock = clock or time.monotonic
    from ..schema.enums import Scene

    if foreground:
        try:
            game.window.bring_to_foreground()
        except Exception:  # noqa: BLE001 -- cosmetic
            pass

    deadline = _clock() + wait_ui_s
    while int(game.ui) != UI_LEVEL and _clock() < deadline:
        _sleep(0.1)
    if int(game.ui) != UI_LEVEL:
        return LevelReport(result="not_in_level")

    obs = game._observer
    b = obs.board()
    scene = Scene(int(b.scene)).code
    level = _adventure_level(game)
    waves = int(getattr(b, "total_waves", 0) or 0)
    name = lineup if lineup is not None else default_lineup(scene)

    if brute:
        collector = None
        if collect:
            collector = collector_factory(game) if collector_factory is not None else _make_collector(game)
        blog = _brute_loop(game, collector=collector, sleep=_sleep, clock=_clock,
                           on_event=on_event, deadline_s=wait_ui_s)
        coll = _collector_summary(collector)
        detail = {"brute": True, "kills": blog.kills, "kill_passes": blog.passes,
                  "hurried": blog.hurries, "collected": coll, "stop_reason": blog.stop_reason}
        if blog.vases_opened:
            detail["vases_opened"] = blog.vases_opened
            detail["vase_boards"] = blog.vase_boards
        if blog.errors:
            detail["errors"] = blog.errors
        if blog.note:
            detail["note"] = blog.note
        return LevelReport(scene=scene, lineup=BRUTE_NAME, level=level, waves=waves, fires=0,
                           collected=int(coll.get("collected", 0) or 0), sun=int(coll.get("sun", 0) or 0),
                           result=("level_complete" if blog.stop_reason == "level_complete"
                                   else (blog.stop_reason or "incomplete")),
                           placed_lineup=False, detail=detail)

    placed = False
    try:
        ncobs = len(game.cobs)
    except Exception:  # noqa: BLE001
        ncobs = 0
    # Bungee Blitz: zombies are dropped into the lineup, cannons are no use.
    # When the runner may adapt the plan, cover the roof with Gloom-shrooms.
    carpet, carpet_note = 0, ""
    blitz = bool(place and reinforce and _is_bungee_blitz(game))
    if blitz:
        if not _has_carpet(game):                  # a second run on the same level keeps what is there
            carpet, carpet_note = _gloom_carpet(game, scene)
        name = "忧郁菇满铺"
    elif place and ncobs < 8 and name is not None:
        try:
            game.place_lineup(_lineup_for_scene(scene, name), clear=True)
            placed = True
        except Exception as exc:  # noqa: BLE001
            return LevelReport(scene=scene, lineup=name, level=level, waves=waves,
                               result="place_failed: %s" % exc)

    # a bare roof lineup: Umbrella Leaves over every cannon, Winter Melons behind
    reinforced, reinforce_note = _reinforce_lineup(game, scene) if (placed and reinforce) else ([], "")
    # Vasebreaker (Adventure 4-5): nothing walks out until the vases are open
    vases_opened, vases_note = _open_vases(game)
    # balloon zombies fly over a cannon lineup: give it something that shoots up
    flyer_plants, flyer_note = _add_flyer_protection(game, scene)

    tcol = int(target_col) if target_col is not None else default_target_col(scene)
    collector = None
    if collect:
        collector = collector_factory(game) if collector_factory is not None else _make_collector(game)

    vase_boards = 1 if vases_opened else 0
    restage = None
    if vases_opened and place and name is not None:
        # Vasebreaker is several boards in one level: when a board is cleared
        # the game wipes the lawn and sets up new vases.  The fire loop calls
        # this when it has no cannon left; it acts only on a fresh board
        # (vases there), so an ordinary "all cannons eaten" stays untouched.
        def restage() -> bool:
            nonlocal vases_opened, vases_note, vase_boards
            try:
                if not game.actions.vases():
                    return False
                game.place_lineup(_lineup_for_scene(scene, name), clear=True)
            except Exception as exc:  # noqa: BLE001
                vases_note = "board %d: lineup not placed: %s" % (vase_boards + 1, exc)
                return False
            n, note = _open_vases(game)
            if note:
                vases_note = note
            if not n:
                return False
            vases_opened += n
            vase_boards += 1
            return True

    log = _strict_fire_loop(game, cycle=cycle, target_col=tcol, collector=collector,
                            sleep=_sleep, clock=_clock, on_event=on_event, deadline_s=wait_ui_s,
                            restage=restage, aim_leaks=aim_leaks, hold_without_cannons=blitz)
    coll = _collector_summary(collector)
    result = "level_complete" if log.stop_reason == "level_complete" else (log.stop_reason or "incomplete")
    detail = {"pairs": log.pairs, "target_col": tcol, "collected": coll, "stop_reason": log.stop_reason}
    if vases_opened or vases_note:
        detail["vases_opened"] = vases_opened
        detail["vase_boards"] = vase_boards
        if vases_note:
            detail["vases_note"] = vases_note
    if log.lost:
        detail["cannons_lost"] = list(log.lost)
    if log.leak_shots:
        detail["leak_shots"] = log.leak_shots
    if blitz:
        detail["carpet"] = carpet
        if carpet_note:
            detail["carpet_note"] = carpet_note
    if reinforced or reinforce_note:
        detail["reinforced"] = [list(x) for x in reinforced]
        if reinforce_note:
            detail["reinforce_note"] = reinforce_note
    if flyer_plants or flyer_note:
        detail["flyer_protection"] = [list(x) for x in flyer_plants]
        if flyer_note:
            detail["flyer_note"] = flyer_note
    return LevelReport(scene=scene, lineup=name, level=level, waves=waves, fires=log.count,
                       mean_abs_delta=log.mean_abs_delta, collected=int(coll.get("collected", 0) or 0),
                       sun=int(coll.get("sun", 0) or 0), result=result, placed_lineup=placed,
                       detail=detail)


#: Plants a bare cannon lineup carries that do nothing for a run in which
#: every plant is placed for free: they are what :func:`_reinforce_lineup`
#: trades for Umbrella Leaves and Winter Melons.
_SPARE_PLANTS = (1, 41, 14)        # Sunflower, Twin Sunflower, Ice-shroom


def _reinforce_lineup(game: Any, scene: str) -> Tuple[List[Tuple[str, int, int]], str]:
    """Make a bare roof cannon lineup able to survive an Adventure level.

    Seen live 2026-12-09 on Adventure 5-1 with the roof default 方块八炮
    (eight cannons, sunflowers, two Umbrella Leaves, three Ice-shrooms): a
    bungee zombie took a cannon in column 4 -- the Umbrella Leaves only cover
    columns 1-3 -- and with nothing but cannons on the roof one Conehead then
    ate its way through a whole row.  So, on roof scenes only:

    1. every cannon must have an Umbrella Leaf within one cell of its left
       cell (what the bungee aims at); spare plants (:data:`_SPARE_PLANTS`)
       are turned into Umbrella Leaves until that holds, taking the cell that
       covers the most uncovered cannons first;
    2. the spare plants left over become Winter Melons, so a zombie that gets
       past the shells is slowed and hit.

    Returns ``(changed, note)`` with ``changed = [(plant, row, col), ...]``
    (1-based).  ``([], "")`` off the roof, when the lineup already has Gloom-
    shrooms / melons, or when the game object cannot say (test fakes)."""
    from ..schema.enums import PlantType

    if scene not in ("RE", "ME"):
        return [], ""
    cob, umbrella = int(PlantType.COB_CANNON), int(PlantType.UMBRELLA_LEAF)
    melon = int(PlantType.WINTER_MELON)
    killers = (int(PlantType.GLOOM_SHROOM), melon, int(PlantType.MELON_PULT))
    try:
        plants = list(game.plants)
        planter, shovel = game.plant, game.shovel
    except Exception:  # noqa: BLE001 -- no board API: nothing to do
        return [], ""
    if any(int(p.type) in killers for p in plants):
        return [], ""
    cell = lambda p: (int(p.row) + 1, int(p.col) + 1)   # noqa: E731
    cobs = [cell(p) for p in plants if int(p.type) == cob]
    umbrellas = [cell(p) for p in plants if int(p.type) == umbrella]
    spare = sorted(cell(p) for p in plants if int(p.type) in _SPARE_PLANTS)
    if not cobs or not spare:
        return [], ""

    def covers(u: Tuple[int, int], c: Tuple[int, int]) -> bool:
        return abs(u[0] - c[0]) <= 1 and abs(u[1] - c[1]) <= 1

    open_cobs = [c for c in cobs if not any(covers(u, c) for u in umbrellas)]
    changed: List[Tuple[str, int, int]] = []
    plan: List[Tuple[int, Tuple[int, int], str]] = []
    while open_cobs and spare:
        best = max(spare, key=lambda s: sum(covers(s, c) for c in open_cobs))
        if not any(covers(best, c) for c in open_cobs):
            break
        spare.remove(best)
        plan.append((umbrella, best, "umbrella_leaf"))
        open_cobs = [c for c in open_cobs if not covers(best, c)]
    plan.extend((melon, s, "winter_melon") for s in spare)
    note = ""
    try:
        for ptype, (r, c), label in plan:
            shovel(r, c, "plant")                  # the Flower Pot under it stays
            planter(ptype, r, c)
            changed.append((label, r, c))
    except Exception as exc:  # noqa: BLE001 -- report it; the level still gets played
        note = "reinforcement stopped after %d plants: %s" % (len(changed), exc)
    if open_cobs:
        note = (note + "; " if note else "") + "cannons without Umbrella Leaf cover: %s" % open_cobs
    return changed, note


def _is_bungee_blitz(game: Any) -> bool:
    try:
        from .levels import is_bungee_blitz

        return bool(is_bungee_blitz(game))
    except Exception:  # noqa: BLE001 -- cannot tell: the ordinary plan
        return False


def _has_carpet(game: Any) -> bool:
    """A carpet is already down (a second run on the same level): more than
    twenty Gloom-shrooms on the board."""
    try:
        return sum(1 for p in game.plants if int(p.type) == 42) > 20
    except Exception:  # noqa: BLE001
        return False


def _gloom_carpet(game: Any, scene: str) -> Tuple[int, str]:
    """Cover a roof with Gloom-shrooms in Pumpkins: the plan for Bungee Blitz.

    There every zombie is dropped onto the lawn by a bungee, most of them in
    the middle of a cannon lineup.  Live 2026-12-09 on Adventure 5-5 the roof
    default lost seven of its eight cannons to zombies standing next to them;
    shells take 3.7 s to arrive, a cannon is eaten in about 3.  A Gloom-shroom
    hits everything in the 3x3 around it at once, so a full carpet has up to
    nine of them on any zombie wherever it lands, and the Pumpkins buy the
    time.

    Clears the lawn, then plants Flower Pot + Gloom-shroom + Pumpkin on every
    cell.  Returns ``(cells planted, note)``; roof scenes only (``(0, "")``
    elsewhere or when the game object has no planting calls)."""
    from ..schema.enums import PlantType, Scene

    if scene not in ("RE", "ME"):
        return 0, ""
    try:
        planter = game.plant
        rows = Scene.from_code(scene).rows
    except Exception:  # noqa: BLE001
        return 0, ""
    pot, gloom, pumpkin = int(PlantType.FLOWER_POT), int(PlantType.GLOOM_SHROOM), int(PlantType.PUMPKIN)
    n = 0
    try:
        clear = getattr(getattr(game, "actions", None), "clear_plants", None)
        if callable(clear):
            clear()
        for c in range(9, 0, -1):                  # the right side first: that is where they land
            for r in range(1, rows + 1):
                planter(pot, r, c)
                planter(gloom, r, c)
                planter(pumpkin, r, c)
                n += 1
    except Exception as exc:  # noqa: BLE001 -- report it; whatever is planted still fights
        return n, "carpet stopped after %d cells: %s" % (n, exc)
    return n, ""


#: Zombie types the cannons do not chase: they are in the air, underground or
#: not a walker (Balloon, Digger, Bungee, Zomboss).
_NOT_A_LEAKER = (16, 17, 20, 25)
#: A zombie's body centre is about this far right of its ``x``.
_ZOMBIE_CENTRE_DX = 57
#: Aim this far left of the body centre: roughly what a walker covers while
#: the shell is in the air (3.73 s at an ordinary walking pace).
_LEAK_LEAD_PX = 50


def _leak_targets(game: Any, default: Any, rows: int, tcol: float) -> Any:
    """Where the next pair should land: ``default`` (the two fixed cells)
    unless a walking zombie has got past the blast zone.

    The strict loop fires at one column and trusts every zombie to be inside
    the blast when a shell lands.  One that is not -- it walked through while
    a pair was missing, or the cycle had a gap -- is never hit again and eats
    its way down the row (Adventure 5-1, live 2026-12-09).  So: for each of
    the two shells, if a walker in the rows it covers has its body centre
    more than 1.5 columns left of the target column, that shell lands on the
    left-most such zombie instead."""
    try:
        zombies = list(game._observer.zombies())
    except Exception:  # noqa: BLE001 -- cannot read zombies: keep the fixed cells
        return default
    limit = (float(tcol) - 1.5) * 80.0
    out = []
    for trow, tc in default:
        lo, hi = max(1, int(trow) - 1), min(int(rows), int(trow) + 1)
        best = None
        for z in zombies:
            try:
                if getattr(z, "dead", False) or int(z.hp) <= 0 or int(z.type) in _NOT_A_LEAKER:
                    continue
                zrow, centre = int(z.row) + 1, float(z.x) + _ZOMBIE_CENTRE_DX
            except Exception:  # noqa: BLE001 -- a half-read record
                continue
            if lo <= zrow <= hi and centre < limit and (best is None or centre < best[1]):
                best = (zrow, centre)
        if best is None:
            out.append((trow, tc))
        else:
            col = min(float(tc), max(1.0, (best[1] - _LEAK_LEAD_PX) / 80.0))
            out.append((best[0], round(col, 2)))
    return tuple(out)


def _add_flyer_protection(game: Any, scene: str) -> Tuple[List[Tuple[str, int, int]], str]:
    """Plant something that can hit balloon zombies when this level has them.

    The 八炮 lineups carry nothing that shoots up: a balloon zombie is only
    stopped if a cannon shell happens to land on it, and one that gets
    through floats straight to the house.  So when the spawn list holds a
    balloon zombie and the board has neither Cattail nor Cactus:

    * six-row (pool) scenes: two Cattails on free water cells -- they home
      in on any row and take balloons first;
    * five-row scenes: one Cactus per row on the left-most free cell (on a
      Flower Pot on the roof).

    Returns ``(placed, note)`` with ``placed = [(plant, row, col), ...]``
    (1-based cells).  ``([], "")`` when there are no balloons, protection is
    already there, or the game object cannot say (test fakes).  A non-empty
    ``note`` says what could not be planted."""
    from ..schema.enums import PlantType, Scene

    balloon = 16                                   # ZombieType.BALLOON
    cattail, cactus = int(PlantType.CATTAIL), int(PlantType.CACTUS)
    try:
        sp = game.spawn
        waves = list(getattr(sp, "waves", None) or [])
        if not any(int(z) == balloon for w in waves for z in w):
            return [], ""
        plants = list(game.plants)
        planter = game.plant
        sc = Scene.from_code(scene)
    except Exception:  # noqa: BLE001 -- no spawn list / no board API: nothing to decide on
        return [], ""
    if any(int(p.type) in (cattail, cactus) for p in plants):
        return [], ""
    occupied = set()
    for p in plants:
        r, c = int(p.row) + 1, int(p.col) + 1
        occupied.add((r, c))
        if int(p.type) == int(PlantType.COB_CANNON):
            occupied.add((r, c + 1))
    placed: List[Tuple[str, int, int]] = []
    notes: List[str] = []
    try:
        if sc.rows == 6:
            free = [(r, c) for c in range(1, 10) for r in (3, 4) if (r, c) not in occupied][:2]
            if not free:
                notes.append("balloons in the spawn list but no free water cell for a Cattail")
            for r, c in free:
                planter(cattail, r, c)
                placed.append(("cattail", r, c))
        else:
            roof = scene in ("RE", "ME")
            for r in range(1, sc.rows + 1):
                c = next((x for x in range(1, 10) if (r, x) not in occupied), None)
                if c is None:
                    notes.append("row %d: no free cell for a Cactus" % r)
                    continue
                if roof:
                    planter(int(PlantType.FLOWER_POT), r, c)
                planter(cactus, r, c)
                placed.append(("cactus", r, c))
    except Exception as exc:  # noqa: BLE001 -- report it; the level still gets played
        notes.append("flyer protection failed after %d plants: %s" % (len(placed), exc))
    return placed, "; ".join(notes)


def _lineup_for_scene(scene: str, name: Any) -> Any:
    """What to hand to ``place_lineup`` for a lineup *name* on ``scene``.

    Catalogue names are not unique: 经典八炮 exists for PE and FE, 神之八炮 for
    PE, FE and DE.  Placing by name alone therefore fails on the very
    defaults the campaign uses -- seen live 2026-12-09 on Adventure 4-1 (fog):
    ``'经典八炮' 匹配多个阵型，请用编号``.  Resolve the name together with
    the scene the level is actually on and pass the decoded lineup; anything
    that is not a plain catalogue name of this scene (an index, a code, a
    ``Lineup``, an unknown name) goes through unchanged."""
    if not isinstance(name, str):
        return name
    try:
        from .lineups_default import _resolve

        lu = _resolve(str(scene).strip().upper(), name)
    except Exception:  # noqa: BLE001 -- no catalogue / unknown scene: let place_lineup decide
        lu = None
    return lu if lu is not None else name


def _open_vases(game: Any) -> Tuple[int, str]:
    """Open every Vasebreaker vase on the board with the game's own routine
    (:meth:`pvztools.control.actions.Actions.open_vases`).

    ``(opened, note)``: ``(0, "")`` on a board without vases or a game object
    without the call (every ordinary level); a non-empty ``note`` says why
    vases that are there could not be opened (unsupported build, call
    failed), so the level report shows it instead of a silent timeout."""
    acts = getattr(game, "actions", None)
    lister = getattr(acts, "vases", None)
    opener = getattr(acts, "open_vases", None)
    if not callable(lister) or not callable(opener):
        return 0, ""
    try:
        present = len(lister())
    except Exception:  # noqa: BLE001 -- no grid-item layout on this build: not a board we can read vases on
        return 0, ""
    if not present:
        return 0, ""
    try:
        return int(opener() or 0), ""
    except Exception as exc:  # noqa: BLE001
        return 0, "%d vases, open failed: %s" % (present, exc)
