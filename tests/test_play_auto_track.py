"""Tests for control.play 的 AUTO_TRACK（按阵容自动挑解）。"""
import pytest

from pvztools.control.play import AUTO_TRACK, DEFAULT_TRACK, _auto_track


def test_auto_track_picks_a_real_solution():
    track, label = _auto_track("3C八炮")
    assert hasattr(track, "waves") and len(track.waves) >= 2
    assert "3c八炮" in label or "3C八炮" in label


def test_scene_disambiguates_same_named_lineups():
    """``经典八炮`` 在 PE 和 FE 各有一条，是**不同的阵**。"""
    pe, pe_label = _auto_track("经典八炮", "PE")
    fe, fe_label = _auto_track("经典八炮", "FE")
    assert hasattr(pe, "waves") and hasattr(fe, "waves")
    assert pe_label != fe_label


def test_ambiguous_name_falls_back_and_says_why():
    """名字有歧义又没给场地时，退回默认解并写明原因——不替调用方猜。"""
    track, label = _auto_track("经典八炮")
    assert track == DEFAULT_TRACK
    assert "scene not given" in label and "ambiguous" in label


def test_unknown_lineup_falls_back_without_raising():
    track, label = _auto_track("这个阵不存在")
    assert track == DEFAULT_TRACK and "no solution" in label


def test_per_wave_solution_becomes_one_track():
    """DE 二十炮是 13 波的逐波解，要合成一条整轨道再交给执行器。"""
    track, label = _auto_track("二十炮(极限)", "DE")
    assert hasattr(track, "waves") and len(track.waves) == 13
    assert "de_二十炮" in label


def test_auto_track_is_opt_in_not_the_default():
    """AUTO_TRACK 不能是默认值：挑出来的解不一定适合当前出怪。"""
    assert DEFAULT_TRACK != AUTO_TRACK
    assert isinstance(AUTO_TRACK, str)
