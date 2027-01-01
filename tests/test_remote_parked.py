"""主线程停住的判断：看执行位置，不看计数器（2026-12-30 两次实机崩溃）。"""
from __future__ import annotations

import pytest

from pvztools.control.remote import FrameLockError, RemoteExecutor, RemoteResult


class _Patches:
    def __init__(self):
        self.on = []

    def enable(self, name):
        self.on.append(name)


def _ex(answers):
    t = [0.0]

    def sleep(s):
        t[0] += max(s, 0.01)

    ex = RemoteExecutor(None, None, None, _Patches(), sleep=sleep, read_counter=lambda: 7, now=lambda: t[0])
    it = iter(answers)
    ex._park_probe = lambda: next(it)
    return ex


def _result():
    return RemoteResult.__new__(RemoteResult)


def _run(ex):
    r = _result()
    r.attempts, r.durations, r.history, r.freeze_status, r.frozen_tick = 0, [], [], [], None
    return ex._block_and_freeze(r, [False]), r


def test_waits_until_the_thread_sits_on_the_jump():
    tick, r = _run(_ex([False] * 5 + [True]))       # 计数器一直不动，但线程还在算这一帧
    assert tick == 7 and r.freeze_status == ["parked"] and r.freeze_confirmed
    assert r.durations[0] >= 0.05


def test_refuses_when_it_never_parks():
    import itertools
    with pytest.raises(FrameLockError):
        _run(_ex(itertools.repeat(False)))


def test_falls_back_to_the_counter_when_it_cannot_tell():
    _, r = _run(_ex([None]))
    assert r.freeze_status == ["stable"]
