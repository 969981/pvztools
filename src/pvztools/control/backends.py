"""Action backends: one interface, two ways of acting on the game (DESIGN §6).

* ``mode == "remote"`` -- :class:`RemoteBackend` wraps
  :class:`~pvztools.control.actions.Actions` (shellcode remote calls).  These
  have *修改器* semantics: ``put_plant`` ignores sun and card cooldown, the
  seed bank is not touched, cobs fire regardless of the cursor.  With
  ``pay=True`` a planting must have a ready card and enough sun, and it is
  charged the way the game charges a real one (sun down, card on cooldown).
  On a roof a flower pot is put under a plant that has none (``auto_pot``).
* ``mode == "input"`` -- :class:`~pvztools.control.input_backend.InputBackend`
  posts ``WM_LBUTTONDOWN/UP`` to the game window and therefore plays by the
  game's rules (a card must be usable, the shovel must be shown, ...).

Both expose the :class:`ActionBackend` protocol so a track executor can be
written once:

    plant_card(slot_or_plant, row, col)   # seed slot (int 0-based) or plant
    shovel(row, col)
    fire_cob(cob_rowcol, row, col)        # cob = 1-based (row, col) of its LEFT cell
    fire_cobs([(cob, (row, col)), ...])
    click(x, y)                           # raw client-pixel click (input only)
    mode                                  # "remote" | "input"

Rows / columns are 1-based everywhere, like :mod:`pvztools.control.actions`.
"""
from __future__ import annotations

from typing import Any, List, Optional, Sequence, Tuple, Union

from ..schema.enums import PlantType
from ..schema.timing import card_cd, plant_cost
from .actions import ActionError, resolve_plant

try:  # Python 3.8+ has typing.Protocol; keep a no-op fallback anyway.
    from typing import Protocol, runtime_checkable
except ImportError:  # pragma: no cover
    Protocol = object  # type: ignore

    def runtime_checkable(cls):  # type: ignore
        return cls

__all__ = ["ActionBackend", "RemoteBackend", "BackendError", "CobRowCol", "SlotOrPlant",
           "FODDER_PLANTS", "pick_fodder"]

CobRowCol = Tuple[int, int]
SlotOrPlant = Union[int, str, Any]
MAX_SLOTS = 10
IMITATER_ID = 48
FLOWER_POT = 33
COFFEE_BEAN = 35
COB_CANNON_ID = 47
#: ``Board.scene`` of the two roof scenes (RE / ME)
ROOF_SCENES = (4, 5)
#: ``LawnApp.game_mode`` of Survival: Endless (upgrade plants get dearer there)
SURVIVAL_ENDLESS_MODES = range(11, 16)
#: Auto fodder (track ``C`` / ``c``, ``Action.plant is None``): the AvZ
#: preference order 小喷菇 / 花盆 / 胆小菇 / 阳光菇 / 向日葵 (plant ids).
FODDER_PLANTS: Tuple[int, ...] = (8, 33, 13, 9, 1)


class BackendError(ActionError):
    """A backend refused or could not perform an action."""


@runtime_checkable
class ActionBackend(Protocol):
    """Common surface of :class:`RemoteBackend` and ``InputBackend``."""

    mode: str

    def plant_card(self, slot_or_plant: SlotOrPlant, row: int, col: int, imitater: bool = False,
                   asleep: bool = False) -> Any: ...

    def shovel(self, row: int, col: int) -> Any: ...

    def fire_cob(self, cob_rowcol: CobRowCol, row: int, col: float) -> Any: ...

    def fire_cobs(self, fires: Sequence[Tuple[CobRowCol, Tuple[int, float]]]) -> Any: ...

    def click(self, x: int, y: int) -> Any: ...


def is_slot(slot_or_plant: SlotOrPlant) -> bool:
    """``True`` when the argument names a seed-bank slot (small int, 0-based)
    rather than a plant (name / PlantType / plant id).  Plant ids and slot
    numbers overlap (0..9), so *plain ints below MAX_SLOTS are slots*; pass a
    plant name or a ``PlantType`` member to mean the plant."""
    if isinstance(slot_or_plant, bool):
        return False
    if type(slot_or_plant) is int:
        return 0 <= slot_or_plant < MAX_SLOTS
    return False


def pick_fodder(seeds: Sequence[Any], prefer: Sequence[int] = FODDER_PLANTS) -> Tuple[int, bool]:
    """Choose the fodder card for an *auto* fodder action
    (``plant_card(None, ...)``): the first plant of ``prefer`` that has a
    **usable** card in ``seeds`` (plain card first, then an Imitater copy).
    Returns ``(plant_id, imitater)``; raises :class:`BackendError` when no
    fodder card is usable."""
    seeds = list(seeds)
    for pid in prefer:
        for s in seeds:
            if int(s.type) == pid and getattr(s, "usable", True):
                return pid, False
        for s in seeds:
            if int(s.type) == IMITATER_ID and int(getattr(s, "imitater_type", -1)) == pid \
                    and getattr(s, "usable", True):
                return pid, True
    have = ", ".join("%d:%s" % (int(s.slot), int(s.type)) for s in seeds if int(s.type) >= 0) or "空"
    raise BackendError("没有可用的垫材卡（自动垫材按 小喷/花盆/胆小/阳光菇/向日葵 挑选；现有：%s）" % have)


def _plant_name(pid: int) -> str:
    try:
        from .actions import plant_label

        return str(plant_label(pid))
    except Exception:  # noqa: BLE001
        return "植物 %d" % pid


class RemoteBackend:
    """Delegate to :class:`~pvztools.control.actions.Actions` (mode ``remote``).

    ``plant_card`` with a *slot* resolves the slot's plant through the
    observer's seed bank (``actions.observer.seeds()``) and then calls
    ``put_plant`` -- by default sun and cooldown are **not** consumed
    (修改器语义).

    ``pay=True`` (needs ``writer``, a :class:`~pvztools.modifier.writes.Writer`):
    every planting needs its card in the seed bank, off cooldown, and enough
    sun -- otherwise :class:`BackendError`, nothing planted -- and afterwards
    the sun is taken and the card starts its cooldown
    (``Writer.seed_was_planted``, what ``SeedPacket::WasPlanted`` does).  The
    price is ``schema.timing.plant_cost`` (upgrade plants +50 per copy on the
    board in Survival: Endless).  :attr:`spent` sums the sun paid.

    ``auto_pot`` (default on): on a roof scene a flower pot is planted first
    on a cell that has none -- the game's own planting function does not
    care and would leave the plant on bare tiles.  In pay mode the pot is
    paid for like any other card.
    """

    mode = "remote"

    def __init__(self, actions: Any, *, pay: bool = False, writer: Any = None, auto_pot: bool = True) -> None:
        if pay and writer is None:
            raise BackendError("pay=True 需要 writer（扣阳光、让卡进冷却要写内存）")
        self.actions = actions
        self.pay = bool(pay)
        self.writer = writer
        self.auto_pot = bool(auto_pot)
        #: sun paid so far (pay mode)
        self.spent = 0

    # -- helpers -------------------------------------------------------------
    def _slot_plant(self, slot: int) -> Tuple[int, bool]:
        observer = getattr(self.actions, "observer", None)
        if observer is None:
            raise BackendError("remote 后端没有 observer，无法按卡槽编号取植物；请直接给植物名")
        for seed in observer.seeds():
            if int(seed.slot) == slot:
                if seed.type < 0:
                    raise BackendError("卡槽 %d 为空" % slot)
                if int(seed.type) == 48:
                    return int(seed.imitater_type), True
                return int(seed.type), False
        raise BackendError("没有卡槽 %d" % slot)

    def _observer(self) -> Any:
        return getattr(self.actions, "observer", None)

    def _pots_needed(self, pid: int, row: int, col: int) -> List[Tuple[int, int]]:
        """Roof cells (1-based) under the plant that have no flower pot.
        ``[]`` off the roof, for a pot / coffee bean, or when the board
        cannot be read."""
        if not self.auto_pot or pid in (FLOWER_POT, COFFEE_BEAN):
            return []
        obs = self._observer()
        try:
            if int(obs.board().scene) not in ROOF_SCENES:
                return []
            potted = {(int(p.row) + 1, int(p.col) + 1) for p in obs.plants(include_dead=False)
                      if int(p.type) == FLOWER_POT and not getattr(p, "dead", False)}
        except Exception:  # noqa: BLE001 -- no observer / not in a level: leave it to put_plant
            return []
        cells = [(int(row), int(col))] + ([(int(row), int(col) + 1)] if pid == COB_CANNON_ID else [])
        return [c for c in cells if c not in potted]

    def _card(self, seeds: Sequence[Any], pid: int, imitater: bool, slot: Optional[int] = None) -> Any:
        """The seed-bank packet that pays for ``pid`` (pay mode)."""
        for s in seeds:
            if slot is not None:
                hit = int(s.slot) == slot
            elif imitater:
                hit = int(s.type) == IMITATER_ID and int(getattr(s, "imitater_type", -1)) == pid
            else:
                hit = int(s.type) == pid
            if hit:
                return s
        raise BackendError("卡槽里没有%s%s 这张卡（pay 模式要有卡才能种）"
                           % ("模仿者·" if imitater else "", _plant_name(pid)))

    def _price(self, pid: int) -> int:
        obs = self._observer()
        endless, copies = False, 0
        try:
            endless = int(obs.game().mode) in SURVIVAL_ENDLESS_MODES
            if endless:
                copies = sum(1 for p in obs.plants(include_dead=False) if int(p.type) == pid)
        except Exception:  # noqa: BLE001 -- mode unknown: table price
            pass
        return plant_cost(PlantType(pid), copies_on_board=copies, survival_endless=endless)

    def _charge_plan(self, pid: int, imitater: bool, slot: Optional[int],
                     pots: Sequence[Tuple[int, int]]) -> List[Tuple[Any, int, int]]:
        """``[(card, plant id, price), ...]`` for this planting, pot first;
        raises :class:`BackendError` when a card is missing / cooling down or
        the sun does not cover the total."""
        obs = self._observer()
        if obs is None:
            raise BackendError("remote 后端没有 observer，pay 模式读不到卡槽和阳光")
        if len(pots) > 1:
            raise BackendError("pay 模式一次只能垫一个花盆（一张花盆卡），这里缺 %d 个" % len(pots))
        seeds = list(obs.seeds())
        plan = [(self._card(seeds, FLOWER_POT, False), FLOWER_POT, self._price(FLOWER_POT)) for _ in pots]
        plan.append((self._card(seeds, pid, imitater, slot), pid, self._price(pid)))
        for card, cpid, _price in plan:
            if not getattr(card, "ready", getattr(card, "usable", True)):
                raise BackendError("%s 还在冷却（%d/%d）" % (
                    _plant_name(cpid), int(getattr(card, "cd_elapsed", 0)), int(getattr(card, "cd_total", 0))))
        total = sum(price for _, _, price in plan)
        sun = int(obs.board().sun)
        if sun < total:
            raise BackendError("阳光不够：要 %d，现有 %d" % (total, sun))
        return plan

    def _charge(self, card: Any, pid: int, price: int) -> None:
        self.writer.seed_was_planted(int(card.slot), card_cd(PlantType(pid)))
        if price:
            sun = int(self._observer().board().sun)
            self.writer.set_sun(max(0, sun - price))
            self.spent += price

    # -- ActionBackend -------------------------------------------------------
    def plant_card(self, slot_or_plant: SlotOrPlant, row: int, col: int, imitater: bool = False,
                   asleep: bool = False) -> Any:
        """Plant a card; see the class docstring for ``pay`` / ``auto_pot``.

        ``imitater=True`` places the Imitater variant of ``slot_or_plant``
        (a slot argument carries its own imitater-ness).  ``asleep=True`` leaves a
        day-scene mushroom asleep, the way a card would plant it: the track wakes
        it with its own coffee bean.  (``put_plant`` wakes it by default, and an
        awake Ice-shroom fires 100 cs after planting instead of 299 after the
        coffee bean -- measured 2026-12-15.)"""
        slot: Optional[int] = None
        if slot_or_plant is None:  # auto fodder: pick from the seed bank
            observer = getattr(self.actions, "observer", None)
            if observer is None:
                raise BackendError("remote 后端没有 observer，无法自动挑选垫材卡；请直接给植物名")
            pid, imitater = pick_fodder(observer.seeds())
        elif is_slot(slot_or_plant):
            slot = int(slot_or_plant)
            pid, imitater = self._slot_plant(slot)
        else:
            pid = resolve_plant(slot_or_plant)
        pots = self._pots_needed(int(pid), row, col)
        plan = self._charge_plan(int(pid), bool(imitater), slot, pots) if self.pay else []
        for i, (pr, pc) in enumerate(pots):
            self.actions.put_plant(pr, pc, FLOWER_POT)
            if plan:
                self._charge(*plan[i])
        out = self._put(row, col, pid, bool(imitater), asleep)
        if plan:
            self._charge(*plan[-1])
        return out

    def _put(self, row: int, col: int, pid: int, imitater: bool, asleep: bool) -> Any:
        # 模仿者照真人点卡那样种（morph=False）：游戏自己 320 拍后才变身。轨道的时刻本来就按
        # timing.IMITATER_EXTRA = 320 往前推了；以前立刻变身，复制核会早 320 拍爆（第 10 期彩排 take101）。
        if asleep:
            return self.actions.put_plant(row, col, pid, imitater=bool(imitater), wake=False, morph=False)
        return self.actions.put_plant(row, col, pid, imitater=bool(imitater), morph=False)

    def shovel(self, row: int, col: int) -> Any:
        return self.actions.remove_plant(row, col)

    def fire_cob(self, cob_rowcol: CobRowCol, row: int, col: float, *, at_tick: Optional[int] = None) -> Any:
        """``at_tick``: frame-lock the call to that ``main_counter`` (DESIGN §6.3)."""
        kw = {} if at_tick is None else {"at_tick": int(at_tick)}
        return self.actions.fire_cob(tuple(cob_rowcol), int(row), float(col), **kw)

    def fire_cobs(self, fires: Sequence[Tuple[CobRowCol, Tuple[int, float]]], *,
                  at_tick: Optional[int] = None) -> Any:
        kw = {} if at_tick is None else {"at_tick": int(at_tick)}
        return self.actions.fire_cobs([(tuple(c), (int(r), float(k))) for c, (r, k) in fires], **kw)

    def cobs_ready(self, cannons: Sequence[CobRowCol]) -> List[bool]:
        """READY (state 37) flag per cannon ``(row, col)`` (left cell); a
        cannon that is not on the board counts as not ready.  Lets the
        scheduler wait for the cooldown instead of failing the shot."""
        cobs = getattr(self.actions, "cobs", None)
        if not callable(cobs):
            return [True] * len(cannons)
        ready = {(int(c.row), int(c.col)): bool(c.ready) for c in cobs()}
        return [ready.get((int(r), int(k)), False) for r, k in cannons]

    def click(self, x: int, y: int) -> Any:
        raise BackendError("remote 后端不支持原始点击 click(%s, %s)；请用 mode='input'" % (x, y))

    def __repr__(self) -> str:
        return "RemoteBackend(%r)" % (self.actions,)
