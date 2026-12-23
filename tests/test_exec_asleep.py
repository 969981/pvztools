"""Day-scene mushrooms with their own coffee bean are planted asleep (2026-12-15).

The remote backend's ``put_plant`` wakes day mushrooms by default, so an
Ice-shroom planted at ``effect - 299`` fired 100 cs later -- about 200 cs
before the effect the track asked for (measured on GOTY: plant 16426, gone
16526).  The scheduler now asks the backend to leave it asleep, and the
coffee bean planted in the same slot wakes it on time.
"""
from pvztools.control.executor import scheduler as sch
from pvztools.schema.enums import PlantType
from pvztools.schema.track.expand import ExpandContext, KIND_COFFEE, KIND_ICE, expand
from pvztools.cli.__main__ import parse_track_text

TRACK = """scene: PE
w1 len 601
  PP 341 @ 25 9
w2 len 601
  I 100 @ 1 1
  PP 341 @ 25 9
"""


def _plan(scene="PE"):
    ctx = ExpandContext(scene=scene, cob_positions=((3, 1), (4, 1), (3, 3), (4, 3)), ice_slots=((1, 1),), wave_count=2)
    return expand(parse_track_text(TRACK.replace("PE", scene), None, "auto"), ctx)


def test_ice_with_coffee_is_marked_asleep():
    steps = sch._steps_from_plan(_plan())
    ice = [s for s in steps if s.kind == KIND_ICE]
    coffee = [s for s in steps if s.kind == KIND_COFFEE]
    assert len(ice) == 1 and len(coffee) == 1
    assert ice[0].asleep and not coffee[0].asleep
    assert not any(s.asleep for s in steps if s.kind == "cob")


def test_night_ice_is_not_asleep():
    steps = sch._steps_from_plan(_plan("NE"))
    assert [s for s in steps if s.kind == KIND_ICE]
    assert not any(s.asleep for s in steps)


class _Rec:
    mode = "remote"

    def __init__(self, with_kw=True):
        self.calls = []
        if not with_kw:
            self.plant_card = self._old

    def plant_card(self, plant, row, col, imitater=False, asleep=False):
        self.calls.append((plant, row, col, asleep))

    def _old(self, plant, row, col, imitater=False):
        self.calls.append((plant, row, col, None))


def _dispatch(backend):
    ex = sch.PlannedExecutor.__new__(sch.PlannedExecutor)
    ex.backend = backend
    ex._remote_modify_used = False
    ex._input_used = False
    for s in sch._steps_from_plan(_plan()):
        if s.kind in (KIND_ICE, KIND_COFFEE):
            ex._dispatch_one(s)
    return backend.calls


def test_dispatch_passes_asleep_to_backends_that_take_it():
    calls = _dispatch(_Rec())
    assert (PlantType.ICE_SHROOM, 1, 1, True) in calls
    assert (PlantType.COFFEE_BEAN, 1, 1, False) in calls


def test_dispatch_falls_back_for_old_backends():
    calls = _dispatch(_Rec(with_kw=False))
    assert {c[0] for c in calls} == {PlantType.ICE_SHROOM, PlantType.COFFEE_BEAN}
    assert all(c[3] is None for c in calls)
