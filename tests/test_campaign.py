"""Campaign orchestrator (control/campaign.py), the strict level runner
(control/play.py play_one_level) and the ``campaign`` CLI command.  No live
game: everything is driven through fakes."""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from pvztools import game as game_mod
from pvztools.cli.__main__ import EXIT_OK, build_parser, cmd_campaign, main
from pvztools.control.campaign import Campaign, CampaignReport
from pvztools.control.play import FALLBACK_LINEUPS, LevelReport, play_one_level


# --- wall clock ----------------------------------------------------------------
class Wall:
    def __init__(self) -> None:
        self.t = 0.0

    def clock(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += max(s, 0.001)


# =============================================================================
# play_one_level: strict fixed-cycle firing against a fake game
# =============================================================================
class Cob:
    def __init__(self, row: int, col: int, ready: bool = True) -> None:
        self.row = row
        self.col = col
        self.ready = ready


class FireRes:
    def __init__(self, tick: Optional[int]) -> None:
        self.fired_tick = tick
        self.state_after = 39  # firing


class _Obs:
    def __init__(self, game: "PGame") -> None:
        self.g = game

    def board(self):
        g = self.g
        return SimpleNamespace(scene=g.scene, clock=g.clock, level_complete=g.clock >= g.complete_at,
                               wave=min(20, g.clock // 200), total_waves=20, level=g.level)


class FakeStrictCollector:
    def __init__(self, award_at: int) -> None:
        self.award_at = award_at
        self.ticks = 0
        self.collected = 0
        self.awards = 0

    def tick(self, sample: Any = None) -> int:
        self.ticks += 1
        return 0

    @property
    def stats(self):
        return SimpleNamespace(summary=lambda: {"collected": self.collected, "calls": self.collected,
                                                "sun": 25 * self.collected, "money": 0,
                                                "level_awards": self.awards, "by_type": {}, "errors": 0})


class PGame:
    """Minimal game for play_one_level: 8 ready cobs, a clock advanced by the
    injected sleep, level completing (ui 3 -> 5) at ``complete_at``."""

    def __init__(self, scene: int = 2, complete_at: int = 1300, ncobs: int = 8) -> None:
        self.ui = 3
        self.scene = scene
        self.clock = 0
        self.complete_at = complete_at
        self.level = 7
        self.remote = True
        self._observer = _Obs(self)
        self.window = SimpleNamespace(bring_to_foreground=self._front)
        cells = [(1, 5), (2, 5), (3, 1), (3, 3), (4, 1), (4, 3), (5, 5), (6, 5)]
        self._cobs = [Cob(r, c) for r, c in cells[:ncobs]]
        self.fired: List[Any] = []
        self.placed: List[Any] = []
        self.actions = SimpleNamespace(fire_cobs=self._fire)
        self.fronted = 0

    def _front(self) -> bool:
        self.fronted += 1
        return True

    @property
    def cobs(self):
        return list(self._cobs)

    def _fire(self, fires, at_tick=None):
        self.fired.append((tuple(fires), at_tick))
        return [FireRes(None if at_tick is None else at_tick + 1) for _ in fires]

    def place_lineup(self, name, clear=True):
        self.placed.append((name, clear))
        return SimpleNamespace(calls=3)

    def make_wall(self) -> Wall:
        w = Wall()
        base_sleep = w.sleep

        def sleep(s: float) -> None:
            base_sleep(s)
            self.clock += 20
            if self.clock >= self.complete_at and self.ui == 3:
                self.ui = 5

        w.sleep = sleep  # type: ignore[assignment]
        return w


def test_play_one_level_fires_and_completes():
    g = PGame(scene=2, complete_at=1300)          # PE, 6-row pool
    w = g.make_wall()
    col = FakeStrictCollector(award_at=0)
    lr = play_one_level(g, cycle=200, collect=True, sleep=w.sleep, clock=w.clock,
                        collector_factory=lambda game: col, wait_ui_s=600.0)
    assert lr.result == "level_complete"
    assert lr.scene == "PE" and lr.lineup == "3C八炮" and lr.level == 7 and lr.waves == 20
    assert lr.fires >= 3
    assert g.fronted == 1 and g.placed == []       # already 8 cobs -> no placement
    # every fire is frame-locked at its target; the fake returns tick = target + 1
    assert lr.mean_abs_delta == 1.0
    # target rows on a 6-row scene are 2 and 5, landing column 8 (3C八炮 default)
    (first_fires, at_tick) = g.fired[0]
    targets = [tg for _, tg in first_fires]
    assert targets == [(2, 8), (5, 8)] and at_tick == 5
    assert col.ticks > 0


def test_play_one_level_places_lineup_when_few_cobs():
    g = PGame(scene=2, complete_at=200, ncobs=8)
    g._cobs = g._cobs[:2]                            # only 2 cobs -> needs placement
    w = g.make_wall()
    lr = play_one_level(g, cycle=100, collect=False, sleep=w.sleep, clock=w.clock,
                        lineup="经典八炮", wait_ui_s=600.0)
    # 经典八炮 exists for PE and for FE: the name is resolved together with the
    # level's scene, so place_lineup gets the decoded PE lineup, not a bare
    # name it would reject as ambiguous (live 2026-12-09, Adventure 4-1)
    (placed, clear), = g.placed
    assert clear is True and placed.name == "经典八炮" and placed.scene == "PE"
    assert lr.lineup == "经典八炮"                    # the report keeps the name


def test_play_one_level_reports_a_lost_level_as_lost():
    """Leaving ui 3 for the "zombies won" screen (ui 4) is not a cleared level."""
    g = PGame(scene=2, complete_at=10 ** 9)        # never completes by itself
    w = g.make_wall()
    inner = w.sleep

    def sleep(s: float) -> None:
        inner(s)
        if g.clock >= 500:
            g.ui = 4                               # the zombies ate the brain

    lr = play_one_level(g, cycle=200, collect=False, sleep=sleep, clock=w.clock, wait_ui_s=600.0)
    assert lr.result == "level_lost" and lr.ok is False


def _roof_default_plants():
    """The roof default 方块八炮 as the board shows it (0-based row / col)."""
    cells = {47: [(1, 1), (1, 4), (2, 4), (3, 1), (3, 4), (4, 4), (5, 1), (5, 4)],   # cannons
             37: [(2, 2), (4, 2)],                                                    # umbrella leaves
             41: [(2, 1), (2, 3), (4, 1), (4, 3)],                                    # twin sunflowers
             14: [(1, 3), (3, 3), (5, 3)]}                                            # ice-shrooms
    return [SimpleNamespace(type=t, row=r - 1, col=c - 1) for t, rc in cells.items() for r, c in rc]


def _garden_game(plants):
    log: List[Any] = []
    g = SimpleNamespace(plants=plants,
                        plant=lambda what, r, c: log.append(("plant", int(what), r, c)),
                        shovel=lambda r, c, layer="all": log.append(("shovel", layer, r, c)))
    return g, log


def test_reinforce_roof_lineup_covers_every_cannon_and_adds_winter_melons():
    """Live 2026-12-09 (Adventure 5-1, lost): a bungee zombie took a cannon in
    column 4 -- the two Umbrella Leaves only cover columns 1-3 -- and nothing
    but cannons stood between a Conehead and the house."""
    from pvztools.control.play import _reinforce_lineup

    g, log = _garden_game(_roof_default_plants())
    changed, note = _reinforce_lineup(g, "RE")
    assert note == ""
    assert changed[:2] == [("umbrella_leaf", 2, 3), ("umbrella_leaf", 4, 3)]      # cover the column-4 cannons
    assert changed[2:] == [("winter_melon", r, c) for r, c in [(1, 3), (2, 1), (3, 3), (4, 1), (5, 3)]]
    # each change shovels the plant only (the Flower Pot stays), then plants
    assert log[:2] == [("shovel", "plant", 2, 3), ("plant", 37, 2, 3)]
    assert [x for x in log if x[0] == "plant" and x[1] == 44] == [
        ("plant", 44, r, c) for r, c in [(1, 3), (2, 1), (3, 3), (4, 1), (5, 3)]]


def test_reinforce_lineup_leaves_other_scenes_and_armed_lineups_alone():
    from pvztools.control.play import _reinforce_lineup

    g, log = _garden_game(_roof_default_plants())
    assert _reinforce_lineup(g, "PE") == ([], "") and log == []                  # not a roof
    armed = _roof_default_plants() + [SimpleNamespace(type=42, row=0, col=5)]    # a Gloom-shroom is there
    g, log = _garden_game(armed)
    assert _reinforce_lineup(g, "RE") == ([], "") and log == []
    assert _reinforce_lineup(SimpleNamespace(), "RE") == ([], "")                # a game that cannot say


def _zombie(ztype, row, x, hp=270, dead=False):
    return SimpleNamespace(type=ztype, row=row - 1, x=float(x), hp=hp, dead=dead)


def test_leak_targets_follow_a_zombie_that_got_past_the_blast_zone():
    """The strict loop fires at column 8 and nowhere else; a walker that is
    past it is never hit again (Adventure 5-1: a Conehead ate a whole row)."""
    from pvztools.control.play import _leak_targets

    default = ((2, 8), (4, 8))
    zs = [_zombie(2, 4, 300),            # a Conehead in row 4, body centre 357: past the zone
          _zombie(0, 1, 600),            # row 1, centre 657: still inside the zone -> not a leak
          _zombie(16, 5, 100),           # a balloon is not chased
          _zombie(0, 5, 200, dead=True)]
    g = SimpleNamespace(_observer=SimpleNamespace(zombies=lambda: zs))
    aim = _leak_targets(g, default, 5, 8)
    assert aim[0] == (2, 8)                                   # rows 1-3: nothing leaked
    assert aim[1] == (4, round((357 - 50) / 80.0, 2))         # rows 3-5: land on the Conehead
    # two leakers in the same rows: the one further left is taken
    zs.append(_zombie(0, 5, 120))
    assert _leak_targets(g, default, 5, 8)[1] == (5, max(1.0, round((177 - 50) / 80.0, 2)))
    # no zombies / no observer: the fixed cells
    assert _leak_targets(SimpleNamespace(_observer=SimpleNamespace(zombies=lambda: [])), default, 5, 8) == default
    assert _leak_targets(SimpleNamespace(), default, 5, 8) == default


def test_play_one_level_spaces_the_shells_evenly_after_losing_a_pair():
    """Live 2026-12-09 (Adventure 5-1): with three pairs left the 869 cs
    cycle fired in bursts and then left 17 s without a shell.  The spacing is
    stretched to the pairs that are left."""
    g = PGame(scene=2, complete_at=4000)
    w = g.make_wall()
    _lose_cobs_at(g, w, 500, {(5, 5), (6, 5)})     # one whole pair goes at clock 500
    lr = play_one_level(g, cycle=200, collect=False, sleep=w.sleep, clock=w.clock, wait_ui_s=600.0)
    assert lr.result == "level_complete"
    ticks = [at for (_f, at) in g.fired if at is not None]
    before = [b - a for a, b in zip(ticks, ticks[1:]) if b <= 500]
    after = [b - a for a, b in zip(ticks, ticks[1:]) if a >= 900]
    assert before and all(d == 200 for d in before)               # four pairs: the cycle as given
    assert after and all(266 <= d <= 267 for d in after)          # three pairs: 200 * 4 / 3


def test_play_one_level_aims_at_a_leak_when_asked():
    g = PGame(scene=2, complete_at=900)
    g._observer.zombies = lambda: [_zombie(2, 5, 300)]            # row 5 of a six-row scene, past the zone
    w = g.make_wall()
    lr = play_one_level(g, cycle=200, collect=False, sleep=w.sleep, clock=w.clock,
                        wait_ui_s=600.0, aim_leaks=True)
    (fires, _at) = g.fired[0]
    assert [tg for _, tg in fires] == [(2, 8), (5, round((357 - 50) / 80.0, 2))]
    assert lr.detail["leak_shots"] == lr.fires
    g2 = PGame(scene=2, complete_at=900)                          # default: fixed cells, zombies ignored
    g2._observer.zombies = lambda: [_zombie(2, 5, 300)]
    w2 = g2.make_wall()
    lr2 = play_one_level(g2, cycle=200, collect=False, sleep=w2.sleep, clock=w2.clock, wait_ui_s=600.0)
    assert [tg for _, tg in g2.fired[0][0]] == [(2, 8), (5, 8)] and "leak_shots" not in lr2.detail


def test_gloom_carpet_covers_the_whole_roof():
    """Bungee Blitz (live 2026-12-09, Adventure 5-5, lost): zombies are dropped
    into the lineup and ate seven of eight cannons.  The plan there is a
    Gloom-shroom in a Pumpkin on every cell."""
    from pvztools.control.play import _gloom_carpet

    log: List[Any] = []
    cleared: List[int] = []
    g = SimpleNamespace(plant=lambda what, r, c: log.append((int(what), r, c)),
                        actions=SimpleNamespace(clear_plants=lambda: cleared.append(1)))
    n, note = _gloom_carpet(g, "RE")
    assert (n, note) == (45, "") and cleared == [1]
    assert log[:3] == [(33, 1, 9), (42, 1, 9), (30, 1, 9)]         # pot, Gloom-shroom, Pumpkin; right side first
    assert len(log) == 135 and {(r, c) for _, r, c in log} == {(r, c) for r in range(1, 6) for c in range(1, 10)}
    assert _gloom_carpet(g, "PE") == (0, "")                       # roof scenes only


def test_play_one_level_uses_the_carpet_on_bungee_blitz_and_waits_without_cannons():
    g = PGame(scene=4, complete_at=800)            # a roof scene
    g._cobs = []                                   # the carpet has no cannons
    g.mode, g.level = 0, 45                        # Adventure 5-5
    planted: List[Any] = []
    g.plant = lambda what, r, c: planted.append((int(what), r, c))
    g.plants = []
    w = g.make_wall()
    lr = play_one_level(g, cycle=200, collect=False, sleep=w.sleep, clock=w.clock,
                        wait_ui_s=600.0, reinforce=True)
    assert lr.result == "level_complete" and lr.fires == 0 and lr.lineup == "忧郁菇满铺"
    assert lr.detail["carpet"] == 45 and len(planted) == 135 and g.placed == []
    # a lineup the caller chose is not replaced (reinforce off): the ordinary path
    g2 = PGame(scene=4, complete_at=800)
    g2.mode, g2.level = 0, 45
    g2.plant = lambda what, r, c: planted.append("never")
    w2 = g2.make_wall()
    lr2 = play_one_level(g2, cycle=200, collect=False, sleep=w2.sleep, clock=w2.clock, wait_ui_s=600.0)
    assert "carpet" not in lr2.detail and "never" not in planted


def test_play_one_level_keeps_a_carpet_that_is_already_down():
    g = PGame(scene=4, complete_at=600)
    g._cobs = []
    g.mode, g.level = 0, 45
    planted: List[Any] = []
    g.plant = lambda what, r, c: planted.append((int(what), r, c))
    g.plants = [SimpleNamespace(type=42, row=r, col=c) for r in range(5) for c in range(9)]
    w = g.make_wall()
    lr = play_one_level(g, cycle=200, collect=False, sleep=w.sleep, clock=w.clock,
                        wait_ui_s=600.0, reinforce=True)
    assert lr.result == "level_complete" and planted == [] and g.placed == []
    assert lr.detail["carpet"] == 0


def test_campaign_waits_on_the_lost_screen_for_a_person_to_click_try_again():
    """A run started on "the zombies ate your brains" waits for the click and
    then takes the level from its first second."""
    g = CGame(ui=4)
    w = Wall()
    naps = {"n": 0}

    def sleep(s: float) -> None:
        w.sleep(s)
        naps["n"] += 1
        if naps["n"] == 5 and g.ui == 4:
            g.ui = 2                               # the person clicked "try again"

    events: List[Dict[str, Any]] = []
    c = make_campaign(g, count=1, scenes=("RE",), sleep=sleep, clock=w.clock, on_event=events.append)
    rep = c.run()
    assert rep.played == 1 and rep.stop == "count reached"
    assert events[0]["event"] == "waiting" and events[0]["for"] == "try again"

    g2 = CGame(ui=4)                               # nobody clicks
    c2 = make_campaign(g2, count=1, scenes=("RE",), retry_wait_s=3.0)
    rep2 = c2.run()
    assert rep2.played == 0 and "再试一次" in rep2.stop


# --- brute: clear the level instead of playing it ----------------------------------
def _brute_game(complete_at: int = 400, level: int = 47, arrivals=(), scene: int = 4):
    """A roof level with a ``cheats`` object: ``arrivals`` is how many zombies
    each kill pass finds."""
    g = PGame(scene=scene, complete_at=complete_at)
    g.mode, g.level = 0, level
    it = iter(arrivals)
    g.kill_calls = 0
    g.hurried: List[int] = []

    def kill() -> int:
        g.kill_calls += 1
        return next(it, 0)

    def hurry(cs: int = 10) -> bool:
        g.hurried.append(cs)
        return len(g.hurried) <= 2             # the countdown was long twice, then already short

    g.cheats = SimpleNamespace(kill_zombies=kill, hurry_wave=hurry)
    return g


def test_play_one_level_brute_kills_what_shows_up_and_plants_nothing():
    """User, 2026-12-09: "推关每波僵尸一出来直接代码杀了得了"."""
    g = _brute_game(arrivals=(3, 0, 5, 0, 0, 2))
    events: List[Dict[str, Any]] = []
    w = g.make_wall()
    lr = play_one_level(g, cycle=200, collect=False, sleep=w.sleep, clock=w.clock,
                        wait_ui_s=600.0, brute=True, on_event=events.append)
    assert lr.result == "level_complete" and lr.fires == 0 and lr.lineup == "出怪即杀"
    assert g.placed == [] and g.fired == []                       # no lineup, no shells
    d = lr.detail
    assert d["brute"] is True and d["kills"] == 10 and d["kill_passes"] == 3 and d["hurried"] == 2
    assert [e["n"] for e in events if e["event"] == "kill"] == [3, 5, 2]
    assert g.kill_calls >= 6 and set(g.hurried) == {10}           # every poll; the countdown goes to 10 cs
    assert "errors" not in d and "vases_opened" not in d


def test_brute_leaves_the_wave_timer_alone_where_spawning_is_not_plain_waves():
    for mode, level in ((0, 15), (0, 35), (0, 50), (13, 7)):      # whack, vasebreaker, boss, not Adventure
        g = _brute_game(complete_at=200, level=level, arrivals=(1,))
        g.mode = mode
        w = g.make_wall()
        lr = play_one_level(g, collect=False, sleep=w.sleep, clock=w.clock, wait_ui_s=600.0, brute=True)
        assert lr.result == "level_complete" and lr.detail["kills"] == 1
        assert g.hurried == [] and lr.detail["hurried"] == 0, (mode, level)


def test_play_one_level_brute_reports_a_lost_level_as_lost():
    g = _brute_game(complete_at=10 ** 9)
    w = g.make_wall()
    base = w.sleep

    def sleep(s: float) -> None:
        base(s)
        if g.clock >= 100:
            g.ui = 4                                              # "the zombies ate your brains"

    lr = play_one_level(g, collect=False, sleep=sleep, clock=w.clock, wait_ui_s=600.0, brute=True)
    assert lr.result == "level_lost" and not lr.ok


def test_brute_says_so_when_the_kill_call_keeps_failing():
    g = _brute_game(complete_at=10 ** 9)

    def boom() -> int:
        raise RuntimeError("no write access")

    g.cheats = SimpleNamespace(kill_zombies=boom)
    w = g.make_wall()
    lr = play_one_level(g, collect=False, sleep=w.sleep, clock=w.clock, wait_ui_s=600.0, brute=True)
    assert lr.result == "kill error: no write access" and lr.detail["errors"] == 50
    # a game object without the call at all: one clear line, not a hang
    g2 = PGame(scene=4, complete_at=10 ** 9)
    w2 = g2.make_wall()
    lr2 = play_one_level(g2, collect=False, sleep=w2.sleep, clock=w2.clock, wait_ui_s=600.0, brute=True)
    assert lr2.result == "no kill_zombies on this game object"


def test_play_one_level_brute_opens_the_vases_of_every_board():
    """Vasebreaker (Adventure 4-5) is three boards; nothing walks out of a vase
    nobody opened."""
    g = _brute_game(complete_at=1200, level=35, scene=1)
    state = {"vases": 15, "board": 1}

    def open_vases(limit: Any = None) -> int:
        n, state["vases"] = state["vases"], 0
        return n

    g.actions.vases = lambda: [object()] * state["vases"]
    g.actions.open_vases = open_vases
    w = g.make_wall()
    base = w.sleep

    def sleep(s: float) -> None:
        base(s)
        if g.clock >= 400 and state["board"] == 1:                # the game set up the next board
            state["board"], state["vases"] = 2, 15

    lr = play_one_level(g, collect=False, sleep=sleep, clock=w.clock, wait_ui_s=600.0, brute=True)
    assert lr.result == "level_complete"
    assert lr.detail["vases_opened"] == 30 and lr.detail["vase_boards"] == 2


def test_campaign_brute_passes_the_flag_and_takes_any_adventure_level():
    def conveyor(game):                            # an Adventure level the lineup run refuses
        return SimpleNamespace(scene="RE", level=45, is_adventure=True, plantable=False,
                               kind="conveyor", reason="传送带关卡 (conveyor)")

    rep = make_campaign(CGame(ui=1), count=1, classify=conveyor).run()
    assert rep.played == 0 and rep.skipped is not None

    seen: List[Any] = []

    def fake_play(game, *, lineup=None, **kwargs):
        seen.append(kwargs.get("brute"))
        game.ui = 5
        game.idx += 1
        return LevelReport(scene="RE", lineup="出怪即杀", level=45, result="level_complete")

    rep2 = make_campaign(CGame(ui=1), count=1, classify=conveyor, brute=True, play_level=fake_play).run()
    assert rep2.played == 1 and rep2.stop == "count reached" and seen == [True]

    def puzzle(game):                              # not Adventure: the zombies may be the player's own
        return SimpleNamespace(scene="NE", level=1, is_adventure=False, plantable=True,
                               kind="i_zombie", reason="")

    rep3 = make_campaign(CGame(ui=1), count=1, classify=puzzle, brute=True, play_level=fake_play).run()
    assert rep3.played == 0 and rep3.skipped is not None and seen == [True]
    # without brute the flag goes down as False
    seen.clear()
    make_campaign(CGame(ui=1), count=1, play_level=fake_play).run()
    assert seen == [False]


def test_campaign_clicks_try_again_itself_when_asked():
    """Live 2026-12-09: twice a run sat on GAME OVER until its wait ran out
    because nobody was at the keyboard.  With ``click_try_again`` the run
    posts the click itself, trying the point both through the window's
    mapping and as the game's own pixels."""
    from pvztools.control.campaign import TRY_AGAIN_POINT

    def lost_game(works: str):
        g = CGame(ui=4)
        clicks: List[Any] = []

        def click(name: str):
            def fn(x, y, move=False):
                clicks.append((name, x, y, move))
                if name == works:
                    g.ui = 2                       # the level starts over
            return fn

        g.window = SimpleNamespace(bring_to_foreground=lambda: True,
                                   click_logical=click("mapped"), click_client=click("as posted"))
        return g, clicks

    for works, n in (("mapped", 1), ("as posted", 2)):
        g, clicks = lost_game(works)
        events: List[Dict[str, Any]] = []
        rep = make_campaign(g, count=1, scenes=("RE",), click_try_again=True, on_event=events.append).run()
        assert rep.played == 1 and rep.stop == "count reached"
        assert len(clicks) == n and clicks[-1] == (works,) + TRY_AGAIN_POINT + (True,)
        ev = [e for e in events if e["event"] == "try_again"]
        assert ev == [{"event": "try_again", "clicks": n, "coords": works}]
        assert not [e for e in events if e["event"] == "waiting"]

    # the clicks do nothing: fall back to waiting for a person, and say so
    g, clicks = lost_game("neither")
    events = []
    rep = make_campaign(g, count=1, scenes=("RE",), click_try_again=True, retry_wait_s=3.0,
                        on_event=events.append).run()
    assert len(clicks) == 8 and rep.played == 0 and "再试一次" in rep.stop
    assert [e["event"] for e in events][:1] == ["waiting"]
    assert any("did nothing" in n for n in rep.notes)

    # off by default: no click at all
    g, clicks = lost_game("mapped")
    rep = make_campaign(g, count=1, scenes=("RE",), retry_wait_s=3.0).run()
    assert clicks == [] and rep.played == 0


def _flyer_game(waves, plants):
    planted: List[Any] = []
    g = SimpleNamespace(spawn=SimpleNamespace(waves=waves), plants=plants,
                        plant=lambda what, r, c: planted.append((int(what), r, c)))
    return g, planted


def test_flyer_protection_adds_cattails_on_free_water_cells():
    """A cannon lineup has nothing that shoots up; with balloon zombies (16)
    in the spawn list a pool scene gets two Cattails (43) on free water."""
    from pvztools.control.play import _add_flyer_protection

    plants = [SimpleNamespace(type=47, row=2, col=0), SimpleNamespace(type=47, row=3, col=0),  # cobs (3,1-2) (4,1-2)
              SimpleNamespace(type=16, row=2, col=2)]                                          # lily pad on (3,3)
    g, planted = _flyer_game([[0, 2], [16, 0]], plants)
    placed, note = _add_flyer_protection(g, "FE")
    assert placed == [("cattail", 4, 3), ("cattail", 3, 4)] and note == ""
    assert planted == [(43, 4, 3), (43, 3, 4)]


def test_flyer_protection_does_nothing_without_balloons_or_when_already_covered():
    from pvztools.control.play import _add_flyer_protection

    g, planted = _flyer_game([[0, 2, 4]], [])                      # no balloon zombie
    assert _add_flyer_protection(g, "FE") == ([], "") and planted == []
    g, planted = _flyer_game([[16]], [SimpleNamespace(type=26, row=0, col=0)])   # a Cactus is there
    assert _add_flyer_protection(g, "FE") == ([], "") and planted == []
    assert _add_flyer_protection(SimpleNamespace(), "FE") == ([], "")            # a game that cannot say


def test_flyer_protection_on_five_row_scenes_is_one_cactus_per_row():
    from pvztools.control.play import _add_flyer_protection

    g, planted = _flyer_game([[16]], [SimpleNamespace(type=0, row=0, col=0)])    # (1,1) taken
    placed, note = _add_flyer_protection(g, "NE")
    assert placed == [("cactus", 1, 2)] + [("cactus", r, 1) for r in range(2, 6)] and note == ""
    assert planted == [(26, 1, 2)] + [(26, r, 1) for r in range(2, 6)]
    g, planted = _flyer_game([[16]], [])
    placed, note = _add_flyer_protection(g, "RE")                  # roof: a Flower Pot (33) under each
    assert len(placed) == 5 and planted[:2] == [(33, 1, 1), (26, 1, 1)] and len(planted) == 10


def test_flyer_protection_reports_what_it_could_not_plant():
    from pvztools.control.play import _add_flyer_protection

    full_water = [SimpleNamespace(type=16, row=r, col=c) for r in (2, 3) for c in range(9)]
    g, planted = _flyer_game([[16]], full_water)
    placed, note = _add_flyer_protection(g, "PE")
    assert placed == [] and "no free water cell" in note and planted == []


def test_lineup_for_scene_resolves_ambiguous_names_by_scene():
    from pvztools.control.play import _lineup_for_scene

    fe = _lineup_for_scene("FE", "经典八炮")
    pe = _lineup_for_scene("PE", "经典八炮")
    assert fe.scene == "FE" and pe.scene == "PE" and len(fe.cobs()) == 8 and len(pe.cobs()) == 8
    assert _lineup_for_scene("FE", "没有这个阵") == "没有这个阵"      # unknown: unchanged
    assert _lineup_for_scene("FE", 190) == 190                        # an index: unchanged
    assert _lineup_for_scene("??", "经典八炮") == "经典八炮"          # unknown scene: unchanged


def test_play_one_level_opens_vases_before_firing():
    """Vasebreaker (Adventure 4-5): nothing walks out until the vases are open."""
    g = PGame(scene=2, complete_at=600)
    opened: List[int] = []
    g.actions.vases = lambda: [(0, 0x10, 7, 0, 5), (1, 0x20, 7, 1, 6)]
    g.actions.open_vases = lambda: opened.append(len(g.fired)) or 2
    w = g.make_wall()
    lr = play_one_level(g, cycle=200, collect=False, sleep=w.sleep, clock=w.clock, wait_ui_s=600.0)
    assert lr.result == "level_complete"
    assert opened == [0]                           # once, before the first fire
    assert lr.detail["vases_opened"] == 2 and "vases_note" not in lr.detail


def test_play_one_level_replays_each_vasebreaker_board():
    """Live 2026-12-09 (Adventure 4-5): Vasebreaker is several boards in one
    level.  When the first was cleared the game wiped the lawn -- every cannon
    "lost" at once -- and set up new vases; the runner then sat there with
    nothing to fire.  It now puts the lineup back and opens the new vases."""
    g = PGame(scene=2, complete_at=2400)
    boards = {"vases": 2, "wiped": False}
    opened: List[int] = []
    all_cobs = list(g._cobs)
    g.actions.vases = lambda: [(i, 0x10 * (i + 1), 7, i, 6) for i in range(boards["vases"])]

    def open_vases():
        n = boards["vases"]
        boards["vases"] = 0
        opened.append(n)
        return n

    def place_lineup(name, clear=True):
        g.placed.append((getattr(name, "name", name), clear))
        g._cobs = list(all_cobs)                   # the lineup is back
        return SimpleNamespace(calls=3)

    g.actions.open_vases = open_vases
    g.place_lineup = place_lineup
    w = g.make_wall()
    inner = w.sleep

    def sleep(s: float) -> None:
        inner(s)
        if g.clock >= 600 and not boards["wiped"]:  # board 1 cleared: lawn wiped, 3 new vases
            boards["wiped"] = True
            g._cobs = []
            boards["vases"] = 3

    events: List[Dict[str, Any]] = []
    lr = play_one_level(g, cycle=200, collect=False, sleep=sleep, clock=w.clock,
                        wait_ui_s=600.0, on_event=events.append)
    assert lr.result == "level_complete"
    assert opened == [2, 3]                        # both boards' vases
    assert lr.detail["vases_opened"] == 5 and lr.detail["vase_boards"] == 2
    assert g.placed == [("3C八炮", True)]           # put back once, on the second board
    assert [e["event"] for e in events].count("restage") == 1
    fires_after = [at for (_f, at) in g.fired if at is not None and at > 700]
    assert len(fires_after) >= 3                   # firing went on on the second board


def test_fire_loop_does_not_restage_an_ordinary_level_that_lost_its_cannons():
    """No vases on the board: losing every cannon is just that -- the lineup
    is not put back behind the zombies' backs."""
    g = PGame(scene=2, complete_at=1500)
    placed_before = list(g.placed)
    w = g.make_wall()
    _lose_cobs_at(g, w, 300, {(1, 5), (2, 5), (3, 1), (3, 3), (4, 1), (4, 3), (5, 5), (6, 5)})
    lr = play_one_level(g, cycle=200, collect=False, sleep=w.sleep, clock=w.clock, wait_ui_s=600.0)
    assert lr.result == "level_complete" and g.placed == placed_before
    assert "vase_boards" not in lr.detail


def test_play_one_level_reports_a_failed_vase_open():
    g = PGame(scene=2, complete_at=600)
    g.actions.vases = lambda: [(0, 0x10, 7, 0, 5)]

    def boom():
        raise RuntimeError("no open_vase on this build")

    g.actions.open_vases = boom
    w = g.make_wall()
    lr = play_one_level(g, cycle=200, collect=False, sleep=w.sleep, clock=w.clock, wait_ui_s=600.0)
    assert lr.detail["vases_opened"] == 0
    assert "1 vases, open failed" in lr.detail["vases_note"]


def test_play_one_level_without_vases_adds_nothing_to_the_report():
    g = PGame(scene=2, complete_at=600)
    w = g.make_wall()
    lr = play_one_level(g, cycle=200, collect=False, sleep=w.sleep, clock=w.clock, wait_ui_s=600.0)
    assert "vases_opened" not in lr.detail and "vases_note" not in lr.detail


def _lose_cobs_at(g: "PGame", w: Wall, when: int, cells) -> None:
    """Wrap the wall's sleep: once the game clock reaches ``when``, the
    cannons on ``cells`` disappear (eaten)."""
    inner = w.sleep

    def sleep(s: float) -> None:
        inner(s)
        if g.clock >= when:
            g._cobs = [c for c in g._cobs if (c.row, c.col) not in cells]

    w.sleep = sleep  # type: ignore[assignment]


def test_play_one_level_keeps_firing_after_a_cannon_is_eaten():
    """Live 2026-12-09 (Adventure 3-10): a cannon of the third pair was gone,
    the loop waited for that pair forever and never fired again -- 2 fires in
    a 30-wave level.  A lost cannon must only cost its own slot."""
    g = PGame(scene=2, complete_at=3000)
    w = g.make_wall()
    _lose_cobs_at(g, w, 300, {(1, 5)})
    events: List[Dict[str, Any]] = []
    lr = play_one_level(g, cycle=200, collect=False, sleep=w.sleep, clock=w.clock,
                        wait_ui_s=600.0, on_event=events.append)
    assert lr.result == "level_complete"
    assert lr.detail["cannons_lost"] == [(1, 5)]
    assert lr.fires >= 10                          # roughly one pair per 200 cs up to 3000, not 2
    lost = [e for e in events if e.get("event") == "cannon_lost"]
    assert len(lost) == 1 and lost[0]["cells"] == [(1, 5)] and lost[0]["pairs_left"] == 3
    # after the loss no fire uses the dead cannon, and its old partner is paired up again
    late = [cells for (fires, at) in g.fired if at is not None and at > 400 for (cells, _tg) in fires]
    assert (1, 5) not in late and (2, 5) in late


def test_play_one_level_with_every_cannon_gone_still_waits_for_the_level_to_end():
    g = PGame(scene=2, complete_at=1500)
    w = g.make_wall()
    _lose_cobs_at(g, w, 300, {(1, 5), (2, 5), (3, 1), (3, 3), (4, 1), (4, 3), (5, 5), (6, 5)})
    lr = play_one_level(g, cycle=200, collect=False, sleep=w.sleep, clock=w.clock, wait_ui_s=600.0)
    assert lr.result == "level_complete"           # the other plants won it; we kept collecting
    assert len(lr.detail["cannons_lost"]) == 8
    assert 1 <= lr.fires <= 3                      # only the fires before the cannons went


def test_play_one_level_not_in_level_returns_early():
    g = PGame()
    g.ui = 1
    w = Wall()
    lr = play_one_level(g, sleep=w.sleep, clock=w.clock, wait_ui_s=0.2)
    assert lr.result == "not_in_level" and lr.fires == 0


# =============================================================================
# Campaign: full state machine with injected navigation fakes
# =============================================================================
class CMenu:
    """ui 1 -> 2 (start_adventure), ui 5 -> 1 (award_continue)."""

    def __init__(self, game: "CGame") -> None:
        self.game = game
        self.calls: List[str] = []

    def start_adventure(self, wait: float = 10.0):
        self.calls.append("adventure")
        self.game.ui = 2
        return 2

    def award_continue(self, wait: float = 10.0):
        self.calls.append("award")
        self.game.ui = 1
        return 1


class CChooser:
    def __init__(self, game: "CGame") -> None:
        self.game = game
        self.picks: List[Any] = []

    def select_and_start(self, types, wait: float = 10.0) -> bool:
        self.picks = list(types)
        self.game.ui = 3
        return True


class FakePatches:
    def __init__(self, *names: str) -> None:
        self.enabled = set(names)
        self.disabled: List[str] = []

    def disable(self, name: str) -> None:
        self.enabled.discard(name)
        self.disabled.append(name)


class CGame:
    def __init__(self, ui: int = 1) -> None:
        self.ui = ui
        self.idx = 0
        self.current_scene = "PE"
        self.mode = 0
        self.board = SimpleNamespace(scene=2, level=1)
        self.remote = True
        self.window = SimpleNamespace(bring_to_foreground=lambda: True)
        self._patches = FakePatches("background_running")


def make_campaign(g: CGame, *, scenes=("PE", "DE"), plantable_at=None, **kw) -> Campaign:
    w = Wall()

    def fake_classify(game):
        sc = scenes[min(game.idx, len(scenes) - 1)]
        game.current_scene = sc
        plantable = True if plantable_at is None else (game.idx < plantable_at)
        reason = "" if plantable else "传送带关卡 (conveyor)"
        return SimpleNamespace(scene=sc, level=game.idx + 1, is_adventure=plantable,
                               plantable=plantable, kind="adventure" if plantable else "conveyor",
                               reason=reason)

    def fake_play(game, *, lineup=None, **kwargs):
        game.ui = 5
        lr = LevelReport(scene=game.current_scene, lineup=lineup, level=game.idx + 1, waves=20,
                         fires=6, mean_abs_delta=1.0, collected=3, result="level_complete")
        game.idx += 1
        return lr

    kw.setdefault("classify", fake_classify)
    kw.setdefault("play_level", fake_play)
    kw.setdefault("menu_factory", lambda game: CMenu(game))
    kw.setdefault("chooser_factory", lambda game: CChooser(game))
    kw.setdefault("cutscene_factory", lambda game: None)
    kw.setdefault("sleep", w.sleep)
    kw.setdefault("clock", w.clock)
    kw.setdefault("quiet", True)
    return Campaign(g, **kw)


def test_campaign_plays_two_levels_with_scene_defaults():
    g = CGame(ui=1)
    c = make_campaign(g, count=2, scenes=("PE", "DE"))
    rep = c.run()
    assert rep.played == 2 and rep.stop == "count reached"
    assert [l.scene for l in rep.levels] == ["PE", "DE"]
    # the campaign picked the scene-default 八炮 lineup for each scene
    assert rep.levels[0].lineup == FALLBACK_LINEUPS["PE"] == "3C八炮"
    assert rep.levels[1].lineup == FALLBACK_LINEUPS["DE"] == "神之八炮"
    # award screen dismissed once per level; back on the menu at the end
    assert c.menu.calls == ["adventure", "award", "adventure", "award"] and g.ui == 1
    # aggregation
    assert rep.total_fires == 12 and rep.total_collected == 6 and rep.mean_abs_delta == 1.0
    # patches released in the finally
    assert rep.released == ["background_running"] and g._patches.enabled == set()


def test_campaign_lineup_override_applies_to_every_level():
    g = CGame(ui=1)
    c = make_campaign(g, count=2, scenes=("PE", "DE"), lineup="我的阵")
    rep = c.run()
    assert [l.lineup for l in rep.levels] == ["我的阵", "我的阵"]


def test_campaign_skips_non_plantable_level_and_stops():
    g = CGame(ui=1)
    # level 0 plays, level 1 classifies as non-plantable -> skip + stop
    c = make_campaign(g, count=5, scenes=("PE", "DE", "NE"), plantable_at=1)
    rep = c.run()
    assert rep.played == 1
    assert rep.skipped is not None and "conveyor" in rep.skipped["reason"]
    assert "non-adventure" in rep.stop
    assert g._patches.enabled == set()             # still released


def test_campaign_auto_stops_at_first_non_adventure():
    g = CGame(ui=1)
    c = make_campaign(g, count=1, auto=True, scenes=("PE", "DE"), plantable_at=2)
    rep = c.run()
    # auto ignores count: plays 2 levels, stops when level 2 is non-plantable
    assert rep.played == 2 and rep.skipped is not None


def test_campaign_starts_from_award_screen():
    g = CGame(ui=5)
    c = make_campaign(g, count=1, scenes=("PE",))
    rep = c.run()
    assert rep.played == 1 and c.menu.calls[0] == "award"


def test_campaign_keeps_the_game_running_when_the_window_loses_focus():
    """Live 2026-12-09: the user clicked another window during a run and the
    game paused.  The campaign turns on background_running for the whole run
    and releases it at the end."""
    g = CGame(ui=1)

    class Patches(FakePatches):
        def __init__(self) -> None:
            super().__init__()
            self.enable_log: List[str] = []

        def enable(self, name: str) -> None:
            self.enabled.add(name)
            self.enable_log.append(name)

    g._patches = Patches()
    c = make_campaign(g, count=2, scenes=("PE", "DE"))
    rep = c.run()
    assert rep.played == 2
    assert g._patches.enable_log == ["background_running"]      # once, not per level
    assert rep.released == ["background_running"] and g._patches.enabled == set()


def test_campaign_runs_without_a_patch_grant():
    g = CGame(ui=1)

    class Refusing(FakePatches):
        def enable(self, name: str) -> None:
            raise PermissionError("patches not allowed")

    g._patches = Refusing()
    c = make_campaign(g, count=1, scenes=("PE",))
    rep = c.run()
    assert rep.played == 1
    assert any("background_running not enabled" in n for n in rep.notes)


def test_campaign_handles_a_level_without_a_seed_chooser():
    """Live 2026-12-09 (Adventure 3-10, a conveyor level): the ui sits on 2
    during the intro pan and then goes to 3 by itself -- there is no chooser
    to click.  The campaign must carry on instead of dying on the chooser's
    "需要在选卡界面，现在 game_ui=3"."""
    g = CGame(ui=1)

    class NoChooser:
        def __init__(self, game) -> None:
            self.game = game

        def select_and_start(self, types, wait: float = 10.0) -> bool:
            self.game.ui = 3                       # the level started by itself meanwhile
            raise RuntimeError("选卡并开始：需要在选卡界面（game_ui=2），现在 game_ui=3")

    c = make_campaign(g, count=1, scenes=("PE",), chooser_factory=lambda game: NoChooser(game))
    rep = c.run()
    assert rep.played == 1 and rep.stop == "count reached"
    assert any("no seed chooser" in n for n in rep.notes)


def test_campaign_stops_with_a_reason_when_the_chooser_really_fails():
    g = CGame(ui=1)

    class Broken:
        def __init__(self, game) -> None:
            pass

        def select_and_start(self, types, wait: float = 10.0) -> bool:
            raise RuntimeError("boom")             # the ui is still 2: a real failure

    c = make_campaign(g, count=1, scenes=("PE",), chooser_factory=lambda game: Broken(game))
    rep = c.run()                                  # no traceback out of run()
    assert rep.played == 0 and "选卡后未进入关卡" in rep.stop
    assert any(n.startswith("chooser: boom") for n in rep.notes)
    assert g._patches.enabled == set()             # patches still released


def _done_level(game, lineup):
    lr = LevelReport(scene=game.current_scene, lineup=lineup, level=game.idx + 1, waves=20,
                     fires=6, mean_abs_delta=1.0, collected=3, result="level_complete")
    game.idx += 1
    return lr


def test_campaign_waits_for_the_level_end_fade_before_the_award_screen():
    """Live 2026-12-09 (Adventure 3-8): the level runner returns on
    ``board.level_complete`` while the ui is still 3 for a few seconds (the
    award flies up, the screen fades).  The campaign must wait for the award
    screen instead of seeing ui 3 again: one report per level, the award
    dismissed, and a count-limited run does not leave the award screen up."""
    g = CGame(ui=1)
    w = Wall()
    pending = {"n": 0}

    def sleep(s: float) -> None:
        w.sleep(s)
        if pending["n"] > 0:
            pending["n"] -= 1
            if pending["n"] == 0 and g.ui == 3:
                g.ui = 5

    def slow_play(game, *, lineup=None, **kwargs):
        pending["n"] = 20                       # the ui lingers on 3 for 20 more polls
        return _done_level(game, lineup)

    c = make_campaign(g, count=2, scenes=("PE", "DE"), play_level=slow_play, sleep=sleep, clock=w.clock)
    rep = c.run()
    assert rep.played == 2 and rep.stop == "count reached"
    assert [l.level for l in rep.levels] == [1, 2]            # no level counted twice
    assert c.menu.calls == ["adventure", "award", "adventure", "award"] and g.ui == 1


def test_campaign_stops_for_a_person_when_the_award_screen_opens_the_shop():
    """After Adventure 4-4 (and 2-4, 3-4, 5-1, 5-4) Continue is not a plain
    "next level": the menu refuses it (AwardNeedsUser) and the campaign stops
    with a reason a person can act on, instead of going on to wait and count."""
    g = CGame(ui=1)

    class AwardNeedsUser(Exception):
        pass

    class ShopMenu(CMenu):
        def award_continue(self, wait: float = 10.0):
            self.calls.append("award")
            raise AwardNeedsUser("奖励界面继续：这一步后面是戴夫的商店（4-4 之后）")

    c = make_campaign(g, count=3, scenes=("PE", "DE", "NE"), menu_factory=lambda game: ShopMenu(game))
    rep = c.run()
    assert rep.played == 1 and "奖励界面要手动点过去" in rep.stop
    assert any("戴夫的商店" in n for n in rep.notes)
    assert c.menu.calls == ["adventure", "award"]   # asked once, did not go on
    assert g.ui == 5                                # left on the award screen for the person

    g2 = CGame(ui=5)                                # a run that starts on that award screen
    c2 = make_campaign(g2, count=1, scenes=("PE",), menu_factory=lambda game: ShopMenu(game))
    rep2 = c2.run()
    assert rep2.played == 0 and "奖励界面要手动点过去" in rep2.stop


def test_campaign_stops_when_the_ui_never_leaves_the_level():
    g = CGame(ui=1)

    def stuck_play(game, *, lineup=None, **kwargs):
        return _done_level(game, lineup)        # the ui stays 3 forever

    c = make_campaign(g, count=3, scenes=("PE",), play_level=stuck_play, level_end_wait_s=5.0)
    rep = c.run()
    assert rep.played == 1 and "ui still 3" in rep.stop
    assert any("level end" in n for n in rep.notes)
    assert c.menu.calls == ["adventure"]        # no award call, no second level


# =============================================================================
# The real LevelInfo shape (no is_adventure flag; enum kind; adventure_level):
# _plantable derives adventure from mode==0, _skip_info reads adventure_level
# and stringifies the LevelKind enum.
# =============================================================================
def test_plantable_try_then_stop():
    from pvztools.control.campaign import _plantable
    from pvztools.control.levels import LevelInfo, LevelKind

    def li(kind, plantable=True, mode=0):
        return LevelInfo(kind=kind, plantable=plantable, has_chooser=True, mode=mode,
                         scene="PE", adventure_level=None, reason="")

    # TRY: any plant-defense level is attempted (place lineup + fire), including
    # conveyor, survival, last-stand and the final boss.
    assert _plantable(li(LevelKind.ADVENTURE)) is True
    assert _plantable(li(LevelKind.CONVEYOR)) is True     # PutPlant bypasses the belt
    assert _plantable(li(LevelKind.SURVIVAL, mode=1)) is True
    assert _plantable(li(LevelKind.MINIGAME, mode=31)) is True   # Last Stand
    assert _plantable(li(LevelKind.BOSS)) is True

    # STOP only where planting is inherently meaningless.
    assert _plantable(li(LevelKind.I_ZOMBIE, mode=61)) is False
    assert _plantable(li(LevelKind.VASEBREAKER, mode=51)) is False
    # ... except Adventure 4-5 (mode 0), which is forced: lineup + every vase opened
    assert _plantable(li(LevelKind.VASEBREAKER, mode=0)) is True
    assert _plantable(li(LevelKind.VASEBREAKER, plantable=False, mode=0)) is False
    # an explicit plantable=False from the classifier is always honoured.
    assert _plantable(li(LevelKind.MINIGAME, plantable=False)) is False


def test_skip_info_reads_adventure_level_and_stringifies_enum_kind():
    from pvztools.control.campaign import _skip_info
    from pvztools.control.levels import LevelInfo, LevelKind

    info = LevelInfo(kind=LevelKind.CONVEYOR, plantable=False, has_chooser=False, mode=0,
                     scene="PE", adventure_level=5, reason="冒险模式传送带关卡")
    sk = _skip_info(info, ui=3)
    assert sk["level"] == 5                 # from adventure_level, not None
    assert sk["kind"] == "conveyor"         # LevelKind enum -> its string value
    assert sk["scene"] == "PE" and sk["ui"] == 3
    assert sk["reason"] == "冒险模式传送带关卡"
    # and the record round-trips cleanly through the report JSON (no enum repr)
    d = json.loads(json.dumps(sk, ensure_ascii=False, default=str))
    assert d["kind"] == "conveyor"


def test_campaign_stops_on_i_zombie_via_real_levelinfo():
    """End-to-end: a classify that returns the real LevelInfo for an I,Zombie
    stage (planting is meaningless) makes the campaign stop, not play; a
    survival stage in between is still attempted (try-then-stop)."""
    from pvztools.control.levels import LevelInfo, LevelKind

    g = CGame(ui=1)

    def classify_levels(game):
        # level 0 adventure plays; level 1 i_zombie stops the run
        if game.idx == 0:
            return LevelInfo(kind=LevelKind.ADVENTURE, plantable=True, has_chooser=True,
                             mode=0, scene="PE", adventure_level=1, reason="冒险")
        return LevelInfo(kind=LevelKind.I_ZOMBIE, plantable=False, has_chooser=False,
                         mode=61, scene="DE", adventure_level=None, reason="I,Zombie")

    c = make_campaign(g, count=5, scenes=("PE", "DE"), classify=classify_levels)
    rep = c.run()
    assert rep.played == 1
    assert rep.skipped is not None and rep.skipped["kind"] == "i_zombie"
    assert g._patches.enabled == set()


# =============================================================================
# CampaignReport: aggregation, markdown, json
# =============================================================================
def sample_report() -> CampaignReport:
    rep = CampaignReport(target=2, auto=False, stop="count reached")
    rep.levels = [
        LevelReport(scene="PE", lineup="3C八炮", level=7, waves=20, fires=6, mean_abs_delta=1.2,
                    collected=40, result="level_complete"),
        LevelReport(scene="DE", lineup="神之八炮", level=8, waves=20, fires=8, mean_abs_delta=0.8,
                    collected=55, result="level_complete"),
    ]
    rep.released = ["background_running"]
    return rep


def test_campaign_report_markdown_and_json():
    rep = sample_report()
    md = rep.to_markdown()
    for h in ("# 连关报告 (Campaign report)", "## 概要 (Header)", "## 关卡 (Levels)", "## 跳过 (Skipped)"):
        assert h in md
    assert "| 已打关卡 (levels played) | 2 |" in md
    assert "| 总发炮组 (total fire pairs) | 14 |" in md
    assert "| 7 | PE | 3C八炮 | 20 | 6 | 1.2 | 40 | level_complete |" in md
    assert "| 8 | DE | 神之八炮 | 20 | 8 | 0.8 | 55 | level_complete |" in md
    assert "- 无 (none)" in md            # no skip record
    d = json.loads(rep.to_json())
    assert d["played"] == 2 and d["total_collected"] == 95 and d["mean_abs_delta"] == 1.0
    assert d["levels"][0]["lineup"] == "3C八炮" and d["stop"] == "count reached"


def test_campaign_report_markdown_with_skip():
    rep = CampaignReport(target=3, stop="non-adventure level")
    rep.skipped = {"scene": "PE", "level": 9, "kind": "conveyor", "reason": "传送带关卡 (conveyor)"}
    md = rep.to_markdown()
    assert "- 原因 (reason): 传送带关卡 (conveyor)" in md
    assert "| - | - | - | - | 0 | - | 0 | (无 none) |" in md


# =============================================================================
# Game.campaign delegation + CLI
# =============================================================================
def test_game_campaign_delegates(monkeypatch):
    from test_game_api import make_session
    from pvztools.game import Game
    import pvztools.control.campaign as cmod

    s, p = make_session(ui=3)
    g = Game(s, p, write=True, remote=True, foreground=False)
    seen: Dict[str, Any] = {}

    class C:
        def __init__(self, game, **kw):
            seen.update(kw)
            seen["game"] = game

        def run(self):
            return "CAMPAIGN_REPORT"

    monkeypatch.setattr(cmod, "Campaign", C)
    out = g.campaign(3, auto=True, lineup="X", cycle=900)
    assert out == "CAMPAIGN_REPORT" and seen["game"] is g
    assert seen["count"] == 3 and seen["auto"] is True and seen["lineup"] == "X"
    assert seen["cycle"] == 900 and seen["foreground"] is False


def test_cli_campaign_parsing():
    parser = build_parser()
    a = parser.parse_args(["campaign"])
    assert a.count == "1" and a.func is cmd_campaign
    assert parser.parse_args(["campaign", "3"]).count == "3"
    assert parser.parse_args(["campaign", "auto"]).count == "auto"
    a = parser.parse_args(["campaign", "5", "--lineup", "X", "--cycle", "800", "--remote", "--yes"])
    assert a.count == "5" and a.lineup == "X" and a.cycle == 800 and a.remote and a.yes
    assert a.brute is False and parser.parse_args(["campaign", "6", "--brute"]).brute is True


def test_cli_campaign_brute_reaches_the_campaign(monkeypatch, capsys):
    from test_game_api import make_session
    from pvztools.game import Game

    s, p = make_session(ui=1, in_level=False)
    monkeypatch.setattr(game_mod, "_process_attach", lambda pid, write=False: s)
    monkeypatch.setattr(game_mod, "_grant_remote_handle", lambda session: None)
    monkeypatch.setattr(game_mod, "_acquire_lock", lambda pid: None)
    seen: List[Dict[str, Any]] = []

    def fake_campaign(self, n=1, *, auto=False, lineup=None, cycle=869, on_event=None, **kw):
        seen.append(kw)
        return sample_report()

    monkeypatch.setattr(Game, "campaign", fake_campaign)
    assert main(["campaign", "2", "--remote", "--yes", "--brute"]) == EXIT_OK, capsys.readouterr()
    assert seen[0].get("brute") is True and "出怪即杀" in capsys.readouterr().out
    assert main(["campaign", "2", "--remote", "--yes"]) == EXIT_OK
    assert "brute" not in seen[1]


def test_cli_campaign_requires_remote_and_yes(capsys):
    assert main(["campaign", "2"]) != EXIT_OK
    assert "需要 --remote" in capsys.readouterr().err
    assert main(["campaign", "2", "--remote"]) != EXIT_OK
    assert "--yes" in capsys.readouterr().err
    assert main(["campaign", "bogus", "--remote", "--yes"]) != EXIT_OK
    assert "关卡数或 'auto'" in capsys.readouterr().err


def test_cli_campaign_runs_and_writes_reports(monkeypatch, capsys, tmp_path):
    from test_game_api import make_session
    from pvztools.game import Game

    s, p = make_session(ui=1, in_level=False)
    monkeypatch.setattr(game_mod, "_process_attach", lambda pid, write=False: s)
    monkeypatch.setattr(game_mod, "_grant_remote_handle", lambda session: None)
    monkeypatch.setattr(game_mod, "_acquire_lock", lambda pid: None)

    rep = sample_report()

    def fake_campaign(self, n=1, *, auto=False, lineup=None, cycle=869, on_event=None, **kw):
        return rep

    monkeypatch.setattr(Game, "campaign", fake_campaign)
    out = tmp_path / "c.json"
    md = tmp_path / "c.md"
    rc = main(["campaign", "2", "--remote", "--yes", "--report", str(out), "--md", str(md)])
    assert rc == EXIT_OK, capsys.readouterr()
    text = capsys.readouterr().out
    assert "已打 2 关" in text and "report written" in text
    assert md.read_text(encoding="utf-8").startswith("# 连关报告")
    assert json.loads(out.read_text(encoding="utf-8"))["played"] == 2
