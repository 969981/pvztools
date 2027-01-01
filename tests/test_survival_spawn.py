"""schema.survival_spawn: the round's zombie types and wave budgets."""
import pytest

from pvztools.schema.survival_spawn import (
    MTRand, ZOMBIE_VALUE, level_seed, pick_types, wave_budget,
)

# One Survival: Endless (pool) game of 2026-12-10: the types below were computed
# first and then rolled by the game itself -- 52 of 52 stages identical.
BOARD_SEED, PLAYER_VALUE = 100472360, 1
LIVE = {
    1: [0, 2, 6, 18],
    2: [0, 1, 2, 4, 22],
    3: [0, 2, 5, 14, 18, 20],
    5: [0, 2, 14, 15, 20, 21, 22, 32],
    8: [0, 1, 2, 5, 11, 12, 16, 23, 25, 32, 33],
    9: [0, 5, 8, 12, 16, 17, 18, 20, 21, 25, 32],
    10: [0, 2, 3, 4, 12, 16, 18, 21, 23, 25, 33],
    25: [0, 1, 2, 3, 11, 12, 14, 17, 20, 25, 32],
    50: [0, 2, 3, 4, 6, 7, 12, 16, 18, 20, 21],
    100: [0, 1, 2, 5, 6, 7, 12, 16, 18, 22, 23],
    500: [0, 2, 3, 4, 11, 12, 17, 22, 23, 25, 32],
}


@pytest.mark.parametrize("stage", sorted(LIVE))
def test_types_match_the_live_game(stage):
    types, draws = pick_types(level_seed(PLAYER_VALUE, BOARD_SEED, stage), stage)
    assert types == LIVE[stage]
    assert len([1 for _, ok in draws if ok]) == min(stage + 1, 9)


def test_stage_zero_is_fixed():
    assert pick_types(12345, 0) == ([0, 2, 4], [])
    assert pick_types(12345, 0, mode=3) == ([0, 2], [])


def test_scene_rules():
    for stage in range(1, 40):
        seed = level_seed(PLAYER_VALUE, BOARD_SEED, stage, 15)
        roof, _ = pick_types(seed, stage, scene=4, mode=15)
        assert not set(roof) & {8, 17, 11, 14}          # no dancer / digger / snorkel / dolphin on the roof
        day, _ = pick_types(level_seed(PLAYER_VALUE, BOARD_SEED, stage, 11), stage, scene=0, mode=11)
        assert not set(day) & {11, 14}
        if stage < 5:
            assert 32 not in roof and 32 not in day         # no Giga up to 9 flags


def test_mtrand_is_mt19937_with_the_top_bit_cleared():
    r = MTRand(5489)
    assert [r.next() for _ in range(3)] == [3499211612 & 0x7FFFFFFF, 581869302, 3890346734 & 0x7FFFFFFF]
    assert MTRand(0).mt[0] == 4357


def test_wave_budget():
    assert [wave_budget(0, w) for w in (1, 3, 4, 9)] == [1, 1, 2, 3]
    assert wave_budget(0, 10) == int(4 * 2.5) and wave_budget(0, 20) == int(7 * 2.5)
    assert wave_budget(50, 1) == 401 and wave_budget(50, 9) == 404
    assert wave_budget(50, 10) == int(((1000 + 9) * 2 // 5 + 1) * 2.5) == 1010
    assert wave_budget(5, 20) == int(((100 + 19) * 2 // 5 + 1) * 2.5)
    with pytest.raises(ValueError):
        wave_budget(1, 21)
    assert ZOMBIE_VALUE[32] == 10 and ZOMBIE_VALUE[0] == 1
