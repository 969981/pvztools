"""Which zombie types a Survival round gets, and how many points a wave has.

Pure arithmetic, nothing here touches the game.  Read from the GOTY Steam
exe (1.2.0.1096) and checked on the live game: on two Survival: Endless
runs the types of 52 and of 43 stages were computed first and only then
rolled by the game, and all of them matched (2026-12-10; see
``docs/research/survival-spawn.md``).

* seed -- ``Board::GetLevelRandSeed`` (0x40D550): ``[PlayerInfo+0x20]`` +
  ``[Board+0x5634]`` + stage x 101 + game mode (:func:`level_seed`);
* generator -- a local ``MTRand`` (0x5FD5B0 / 0x5FD690): plain MT19937,
  seed 0 replaced by 4357, output masked to 31 bits, ``Next(n)`` = output
  mod n (:class:`MTRand`);
* types -- 0x429210 (:func:`pick_types`); stage 0 is fixed (0x4295E8);
* points of a wave -- ``Board::PickZombieWaves`` 0x40C7D0 (:func:`wave_budget`).

"Stage" is the number of completed rounds (``Challenge::mSurvivalStage``);
in Survival: Endless flags = 2 x stage.  To predict a live game::

    seed = level_seed(player_value, game.board.board_rand_seed, stage, mode)
    types, _ = pick_types(seed, stage, scene=int(game.board.scene), mode=mode)

with ``player_value`` the dword at ``PlayerInfo + 0x20`` and ``mode`` the
``LawnApp`` game mode (13 = Survival: Endless, pool).
"""
from __future__ import annotations

from typing import Dict, List, Tuple

__all__ = [
    "MTRand", "level_seed", "pick_types", "wave_budget", "MODE_ENDLESS_POOL",
    "ZOMBIE_VALUE", "ZOMBIE_FIRST_WAVE", "ZOMBIE_WEIGHT", "NEVER_PICKED", "MAX_ZOMBIES_PER_WAVE",
]

MODE_ENDLESS_POOL = 13
#: a wave stops at 50 zombies even with points left
MAX_ZOMBIES_PER_WAVE = 50

#: The zombie definition table of the exe (0x723B18, 28 bytes per type):
#: value at +8, first allowed wave at +0x10, pick weight at +0x14.
ZOMBIE_VALUE: Dict[int, int] = {
    0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 2, 6: 4, 7: 7, 8: 5, 9: 1, 10: 1, 11: 3, 12: 7, 13: 3, 14: 3, 15: 3, 16: 2,
    17: 4, 18: 4, 19: 4, 20: 3, 21: 4, 22: 5, 23: 10, 24: 10, 25: 10, 32: 10, 33: 1,
}
ZOMBIE_FIRST_WAVE: Dict[int, int] = {
    0: 1, 1: 1, 2: 1, 3: 5, 4: 1, 5: 1, 6: 5, 7: 5, 8: 5, 9: 1, 10: 5, 11: 10, 12: 10, 13: 10, 14: 10, 15: 10,
    16: 10, 17: 10, 18: 10, 19: 1, 20: 10, 21: 10, 22: 10, 23: 15, 24: 1, 25: 1, 32: 15, 33: 1,
}
ZOMBIE_WEIGHT: Dict[int, int] = {
    0: 4000, 1: 0, 2: 4000, 3: 2000, 4: 3000, 5: 1000, 6: 3500, 7: 2000, 8: 1000, 9: 0, 10: 0, 11: 2000, 12: 2000,
    13: 2000, 14: 1500, 15: 1000, 16: 2000, 17: 1000, 18: 1000, 19: 1, 20: 1000, 21: 1000, 22: 1500, 23: 1500,
    24: 0, 25: 0, 32: 6000, 33: 0,
}
#: drawn but never accepted: bobsled, backup dancer, imp, ducky tube, the six ZomBotany heads, yeti
NEVER_PICKED = (13, 9, 24, 10, 26, 27, 31, 28, 29, 30, 19)


class MTRand:
    """The game's ``MTRand``: MT19937 with seed 0 -> 4357 and the top bit of
    every output cleared."""

    def __init__(self, seed: int) -> None:
        seed &= 0xFFFFFFFF
        if seed == 0:
            seed = 4357
        mt = [seed]
        for i in range(1, 624):
            p = mt[i - 1]
            mt.append((1812433253 * (p ^ (p >> 30)) + i) & 0xFFFFFFFF)
        self.mt = mt
        self.i = 624

    def _twist(self) -> None:
        mt = self.mt
        for k in range(624):
            y = (mt[k] & 0x80000000) | (mt[(k + 1) % 624] & 0x7FFFFFFF)
            mt[k] = mt[(k + 397) % 624] ^ (y >> 1) ^ (0x9908B0DF if y & 1 else 0)
        self.i = 0

    def next(self) -> int:
        if self.i >= 624:
            self._twist()
        y = self.mt[self.i]
        self.i += 1
        y ^= y >> 11
        y ^= (y << 7) & 0x9D2C5680
        y ^= (y << 15) & 0xEFC60000
        y ^= y >> 18
        return y & 0x7FFFFFFF

    def below(self, n: int) -> int:
        """``Next(n)``: the next output mod ``n``."""
        return self.next() % n


def level_seed(player_value: int, board_seed: int, stage: int, mode: int = MODE_ENDLESS_POOL) -> int:
    """``Board::GetLevelRandSeed``: the seed of stage ``stage`` of this game."""
    return (player_value + board_seed + stage * 101 + mode) & 0xFFFFFFFF


def pick_types(seed: int, stage: int, scene: int = 2, mode: int = MODE_ENDLESS_POOL,
               graves: bool = False) -> Tuple[List[int], List[Tuple[int, bool]]]:
    """``(types this round may use, ascending; the draws [(type, accepted)])``.

    ``scene``: 0 day, 1 night, 2 pool, 3 fog, 4 roof, 5 moon (``Board.scene``).
    ``graves``: gravestones on the lawn (no zomboni then).  The flag zombie
    (1), Zomboss (25) and type 33 can be drawn; their weight is 0, so they
    never enter a wave and only use up a slot.
    """
    if stage == 0:
        # not drawn: normal Survival gets regular + conehead, Hard / Endless also buckethead
        return ([0, 2] if 1 <= mode <= 5 else [0, 2, 4]), []
    flags = stage * 2          # the two thresholds are "> 3" and "> 9": x 2 or x 2 + 1 gives the same
    rng = MTRand(seed)
    allowed = {0}
    allowed.add(5 if rng.below(5) == 0 else 2)
    left = min(stage + 1, 9)
    draws: List[Tuple[int, bool]] = []
    guard = 0
    while left > 0 and guard < 100000:
        guard += 1
        t = rng.below(34)
        ok = (t not in allowed
              and (t not in (11, 14) or scene in (2, 3))
              and (scene not in (4, 5) or t not in (17, 8))
              and (not graves or t != 12)
              and (scene in (4, 5) or 11 <= mode <= 15 or t != 20)
              and (flags > 3 or t not in (23, 12))
              and (flags > 9 or t != 32)
              and (mode not in (1, 2, 3) or t < 12)
              and t not in NEVER_PICKED)
        draws.append((t, ok))
        if ok:
            allowed.add(t)
            left -= 1
    return sorted(allowed), draws


def wave_budget(stage: int, wave: int) -> int:
    """Points of wave ``wave`` (1-based, 1..20) of a Survival round.

    Stage 0: ``w // 3 + 1``; later: ``(20 x stage + w) x 2 // 5 + 1`` with
    ``w`` 0-based; flag waves (10, 20) get x 2.5 (truncated).  Each zombie
    costs its :data:`ZOMBIE_VALUE`; a wave ends when the points are gone or
    at :data:`MAX_ZOMBIES_PER_WAVE`.  In Endless flag waves the bungee is
    not checked against the points left, so such a wave can end 1-2 over.
    """
    if not (1 <= wave <= 20):
        raise ValueError("wave must be 1..20, got %r" % (wave,))
    w = wave - 1
    base = (w // 3 + 1) if stage == 0 else ((20 * stage + w) * 2 // 5 + 1)
    return int(base * 2.5) if wave in (10, 20) else base
