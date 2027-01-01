"""GOTY (en 1073 / 1096 / de-es-fr-it 1093) remote-call convention.

The base class already encodes the GOTY branch of every Toolkit call
(features doc §1-§5); this subclass only fixes the family name and marks the
calls whose GOTY convention is not verified.
"""
from __future__ import annotations

from typing import Any

from .base import Convention, Fragment

__all__ = ["GotyConvention"]


class GotyConvention(Convention):
    family = "goty"

    # set_plant_sleeping: EDI=plant; put_grave: ECX=challenge + push ECX;
    # pick_zombie_waves: EDI=board; mower_start: ESI; wisdom_tree: ESI
    # -- all base defaults.

    def cob_fire(self, cob_plant: int, x: int, y: int, asm: Any = None,
                 terminate: bool = False) -> Fragment:
        """``Plant::CobCannonFire`` (GOTY Steam ``0x46D1F0``, source-map §6.5):
        ``push y``, ``push x``, ``EAX=plant``, ``call``; the callee does
        ``ret 8``.  Verified against the disassembly (``mov esi, eax`` prologue,
        ``[esp+0x10]`` = x, ``[esp+0x14]`` = y) and the in-game caller at
        ``0x41323B``."""
        return self._emit_cob_fire("cob_fire", cob_plant, x, y, asm, terminate)

    # -- spawning ------------------------------------------------------------------
    def init_zombie_waves(self, board: int, asm: Any = None, terminate: bool = False) -> Fragment:
        """``Board::InitZombieWaves`` (GOTY Steam 1096 ``0x40E010``): prologue
        ``push ebx; push esi; push edi; mov edi, eax`` -- ``this`` in **EAX**,
        no stack args, plain ``ret``.  It zeroes ``mZombieAllowed`` (0x64
        bytes), lets the Challenge pick this stage's types (Survival: 普僵 +
        路障 / 读报 + ``min(stage + 1, 9)`` random ones), calls
        ``PickZombieWaves`` and resets the wave index and the first-wave
        countdown.  That is exactly what a stage start does, so it is only
        meant for the seed chooser (wave 0): mid-level it would rewind the
        wave counter."""
        frag = self._new("init_zombie_waves", asm)
        frag.mov_reg_imm32("eax", board)
        frag.call_abs(self._addr("init_zombie_waves"))
        return self._finish(frag, terminate)

    # -- Vasebreaker ---------------------------------------------------------------
    def open_vase(self, challenge: int, item: int, asm: Any = None, terminate: bool = False) -> Fragment:
        """``Challenge::ScaryPotterOpenPot`` (GOTY Steam 1096 ``0x42D6B0``): both
        arguments on the stack -- ``push gridItem; push challenge; call`` -- and
        the callee cleans them (``ret 8``).  It is the routine the game itself
        calls to open a vase (three call sites: ``0x42D378``, ``0x42DA17`` and
        the Gargantuar smash in ``Zombie::UpdateZombieGargantuar`` 0x53B602),
        so the vase's content comes out exactly as in play."""
        frag = self._new("open_vase", asm)
        frag.push_imm32(item)
        frag.push_imm32(challenge)
        frag.call_abs(self._addr("open_vase"))
        return self._finish(frag, terminate)

    # -- coins (autocollect) -------------------------------------------------------
    def coin_collect(self, coin: int, asm: Any = None, terminate: bool = False) -> Fragment:
        """``Coin::Collect`` (GOTY Steam 1096 ``0x435DC0``): ``ECX=coin``,
        ``call``; no stack args.  Verified 2026-08-22 against the decompiled
        prologue (``in_ECX``; ``[ecx+0x38]`` = mDead checked first) and the
        in-game auto-collect caller at ``0x435D60``."""
        return self._emit_coin_collect("ecx", coin, asm, terminate)

    # -- menu / seed chooser (control.chooser_mem / control.menu) -----------------
    def seed_chooser_click_seed(self, chooser: int, seed: int, in_bank: bool = False,
                                asm: Any = None, terminate: bool = False) -> Fragment:
        """GOTY ``0x494690`` ClickedSeedInChooser / ``0x4944F0`` ClickedSeedInBank:
        prologue ``push ebp; mov ebp,[esp+8]; push esi; mov esi,eax`` --
        ``this`` in **EAX**, ``ChosenSeed*`` pushed, callee ``ret 4``."""
        fn_name = "chooser_clicked_seed_in_bank" if in_bank else "chooser_clicked_seed_in_chooser"
        target = self._addr(fn_name)
        frag = self._new("seed_chooser_click_seed", asm)
        frag.push_imm32(seed)
        frag.mov_reg_imm32("eax", chooser)
        frag.call_abs(target)
        return self._finish(frag, terminate)

    def seed_chooser_pick_imitater(self, chooser: int, seed: int, imitater_type: int,
                                   pos: Any = None, asm: Any = None, terminate: bool = False) -> Fragment:
        """The body of the Imitater dialog's mouse-down handler (GOTY
        ``0x491A40``, from ``0x491AA5`` on) without the dialog:

        * ``mChosenSeeds[48].mSeedState = SEED_IN_CHOOSER (3)`` and
          ``.mImitaterType = <plant>`` (``[chooser+0xC20]`` / ``[chooser+0xC30]``);
        * ``.mX / .mY`` = the Imitater button's position (``pos``; only where
          the card flies from);
        * ``ClickedSeedInChooser(&mChosenSeeds[48])`` -- the ordinary pick;
        * ``0x494D40`` (this=EDI): refresh the Imitater button.

        The handler then closes the dialog; there is none here.  Offline
        reading only -- not yet tried on the live game."""
        frag = self._new("seed_chooser_pick_imitater", asm, notes=("unverified live",))
        frag.mov_reg_imm32("ecx", seed)
        frag.mov_regdisp_imm32("ecx", 0x24, 3)
        frag.mov_regdisp_imm32("ecx", 0x34, int(imitater_type))
        if pos is not None:
            frag.mov_regdisp_imm32("ecx", 0x00, int(pos[0]))
            frag.mov_regdisp_imm32("ecx", 0x04, int(pos[1]))
        frag.push_imm32(seed)
        frag.mov_reg_imm32("eax", chooser)
        frag.call_abs(self._addr("chooser_clicked_seed_in_chooser"))
        update = self.fn.get("chooser_update_imitater_button")
        if update is not None:
            frag.mov_reg_imm32("edi", chooser)
            frag.call_abs(update)
        return self._finish(frag, terminate)

    def seed_chooser_start(self, chooser: int, asm: Any = None, terminate: bool = False) -> Fragment:
        """GOTY ``0x493C70`` OnStartButton: ``push ebx; mov ebx,[esi+0xD28]``
        -- ``this`` in **ESI**, no stack args, plain ``ret``."""
        target = self._addr("chooser_on_start")
        frag = self._new("seed_chooser_start", asm)
        frag.mov_reg_imm32("esi", chooser)
        frag.call_abs(target)
        return self._finish(frag, terminate)

    def award_start(self, award: int, asm: Any = None, terminate: bool = False) -> Fragment:
        """GOTY ``0x40A310`` AwardScreen::StartButtonPressed: ``push ebp; mov
        ebp,[esp+8]`` -- ``this`` on the stack, ``ret 4``."""
        return self._emit_stack_this("award_start", "award_start_button", award, asm, terminate)

    def game_selector_adventure(self, selector: int, asm: Any = None,
                                terminate: bool = False) -> Fragment:
        """GOTY ``0x450B90`` GameSelector::ClickedAdventure: ``sub esp,0x1C; push
        ebx; push ebp; mov ebp,[esp+0x28]`` -- ``this`` on the stack, ``ret 4``."""
        return self._emit_stack_this("game_selector_adventure", "game_selector_clicked_adventure",
                                     selector, asm, terminate)

    def start_game_mode(self, lawn: int, mode: int, look_for_saved: bool = False,
                        asm: Any = None, terminate: bool = False) -> Fragment:
        """Leave the main menu and start ``mode``, exactly the two calls
        ``GameSelector::Update`` makes when the Adventure hand animation ends
        (GOTY Steam 1096, ``0x44FA3D`` .. ``0x44FA82``)::

            mov esi, lawn ; call LawnApp::KillGameSelector     0x454720: this=ESI, plain ret
            mov esi, lawn ; push look ; push mode
                            call LawnApp::PreNewGame           0x4541D0: this=ESI, ret 8

        ``PreNewGame`` stores ``mode`` in ``LawnApp.game_mode``, resumes the
        saved game of that mode when ``look_for_saved`` (``TryLoadGame``),
        else erases that save and runs ``NewGame`` (``MakeNewBoard`` /
        ``Board::InitLevel`` / ``ShowSeedChooserScreen``).  Neither callee
        checks whether the mode is unlocked: that lives in the screens that
        normally reach it.  ``ESI`` is reloaded before the second call as the
        game does.  Verified against the disassembly of both callees and the
        in-game caller."""
        kill = self._addr("lawn_app_kill_game_selector")
        new = self._addr("lawn_app_pre_new_game")
        frag = self._new("start_game_mode", asm)
        frag.mov_reg_imm32("esi", lawn)
        frag.call_abs(kill)
        frag.mov_reg_imm32("esi", lawn)
        frag.push_imm32(1 if look_for_saved else 0)
        frag.push_imm32(int(mode))
        frag.call_abs(new)
        return self._finish(frag, terminate)
