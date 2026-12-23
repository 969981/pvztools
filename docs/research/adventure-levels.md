# Research: Adventure special levels, vases, profile fields (2026-12-09)

Read from the GOTY Steam 1.2.0.1096 exe by disassembly while pushing a real
profile through Adventure 3-8 .. 3-10 with `pvztools campaign`.  Everything
here was read from the binary or read back from the running game; where the
community data pvztools had copied said something else, the code was changed.

## 1. Which Adventure level plays which rules

The game has one small predicate per mini-game.  Each compares
`LawnApp.game_mode` (`app+0x918`) with the mini-game's own mode and, when the
mode is 0 (Adventure), `PlayerInfo.level` (`[app+0x94C]+0x50`) with one number.

| predicate | mini-game mode | Adventure level | stage |
|---|---|---|---|
| `0x459090` | 17, 33 (Wall-nut Bowling) | 5 | 1-5 |
| `0x4590E0` | 30 (Whack a Zombie) | 15 | 2-5 |
| `0x459110` | 25 (Little Trouble) | 25 | 3-5 |
| `0x459140` | 51..60 (Vasebreaker) | 35 | 4-5 |
| `0x459170` | 47 (Stormy Night) | 40 | 4-10 |
| `0x4591A0` | 48 (Bungee Blitz) | 45 | 5-5 |
| `0x459220` | 35 (final boss) | 50 | 5-10 |

Corrections that followed:

- `control/levels.py` listed level 35 as "the second Wall-nut Bowling level".
  It is Vasebreaker.  `classify` now returns `VASEBREAKER` for it.
- The private symbol table names `0x459140` `LawnApp::IsAdventureMode`; by its
  code it is the Vasebreaker-level test.  (The table itself was not edited.)
- Which Adventure levels use a conveyor belt was **not** read from the exe;
  `CONVEYOR_ADVENTURE_LEVELS` keeps only 1-5 and leaves the rest to the live
  signal.  Seen live: 3-10 has no seed chooser (ui 2 -> 3 by itself).

## 2. Opening a vase

`Challenge::ScaryPotterOpenPot` at `0x42D6B0`: `push gridItem; push challenge;
call`, callee cleans (`ret 8`).  Three call sites: `0x42D378`, `0x42DA17`
(opens the neighbours of a vase) and the Gargantuar smash in
`Zombie::UpdateZombieGargantuar` (`0x53B602`).  Vases are grid items of
type 7; the challenge object is `[board+0x178]`.

In pvztools: profile function `open_vase`, `conv.open_vase`,
`Actions.vases()` / `Actions.open_vases()`, and the level runner opens every
vase after placing the lineup (`play._open_vases`).  Offline tests only --
**not yet run against the game** (first use will be Adventure 4-5).

## 3. Profile fields in memory

`PlayerInfo*` is at `lawn+0x94C`.  The offsets pvztools had from community
data read back exactly what the game shows, and the achievement routine below
uses the same ones:

| field | offset | read back on the test profile |
|---|---|---|
| level | `+0x50` | 28 at Adventure 3-8 |
| money | `+0x54` | 3179, shown as $31,790 |
| times Adventure was finished | `+0x58` | 0 |
| purchases (int array) | `+0x1EC` | only index 21 = 2 (extra seed slots: 6 + 2 = 8) |

`purchases[0]` is the first shop plant (seed type 40): the achievement
routine reads it directly as `[+0x1EC] > 0`.  The other plant indices are
still from community data.

## 4. Achievements are also handed out from the profile state

`ReportAchievement::AchievementInitForPlayer` (`0x44EED0`) runs at the end of
the main-menu setup and calls `GiveAchievement` when:

- times finished `> 0`;
- `0x45B510()` is true (not analysed; by position, the gold trophy);
- times finished `> 0` and (times finished `> 1` or level `>= DAT_00723d38`)
  -- by its shape, the "yetis can appear" rule;
- tree height (`+0x120`) `>= 100`;
- all nine shop plants (seed types 40..48) are available.

The achievement ids travel in a register the decompiler dropped, so which
Steam achievement each one is has not been read.  Practical consequence: a
profile that says "Adventure finished" gets that achievement the next time
the main menu loads, however it got there.

## 5. What the push found in pvztools

| level | time | fire pairs | what happened |
|---|---|---|---|
| 3-8 | 212 s | 24 | cleared; the run then left the award screen up |
| 3-9 | 317 s | 35 | cleared, award dismissed, went on to 3-10 |
| 3-10 | 343 s | 2 | cleared by the rest of the lineup; see below |

- **Award screen**: the level runner returns on `board.level_complete` while
  the ui is still 3 for a few seconds.  `Campaign._post_level` now waits for
  the ui to leave 3.  (Confirmed live on 3-9.)
- **No seed chooser**: on 3-10 the chooser call raised `需要在选卡界面，现在
  game_ui=3` and the run died with the level already running.
  `Campaign._choose` now carries on when the level started by itself.
  (Confirmed live on 3-10.)
- **Two fire pairs on 3-10**: the level had run about 40 s with an empty lawn
  before the lineup went down, and the old loop waited forever for a pair
  with a missing cannon.  The loop now pairs up the cannons that are left.
  That a cannon was eaten is inferred from the log -- the old code recorded
  no cannon states.  (Offline tests only.)
- **Pause on focus loss**: the user clicked another window and the game
  paused (2,640 collector polls skipped as paused).  The campaign now turns
  on `background_running` for the whole run.  (Offline tests only.)

Not done: pausing the game when a run aborts inside a level; logging each
cannon's state when a pair is late.

## 6. Second session, same day: 4-1 .. 4-4

| level | time | fire pairs | what happened |
|---|---|---|---|
| 4-1 | 112 s | 13 | first try placed nothing (ambiguous lineup name); second try cleared |
| 4-2 | 245 s | 27 | cleared |
| 4-3 | 122 s | 13 | first try stopped at the chooser; second try cleared, two Cattails planted |
| 4-4 | 223 s | 25 | cleared, then **the game crashed** on the award screen |

- **Ambiguous lineup name**: the fog default 经典八炮 exists for PE and FE, so
  placing it by name alone failed.  `play._lineup_for_scene` resolves the
  name together with the level's scene.  (Confirmed live on 4-1.)
- **Award screen not there yet**: the ui turns 5 a moment before
  `LawnApp+0x878` is assigned.  `MainMenu.award_continue` now waits up to
  5 s for the object.  (Confirmed live after 4-2.)
- **Seed swap broke a rule that was met**: with a full bank and balloons in
  the spawn list the chooser swapped the Lily Pad out for the Cactus and the
  start then failed on the pool rule.  `ensure_start_safe` now tries each
  candidate against the full rule set.  (Confirmed live on 4-3.)
- **Balloons**: `play._add_flyer_protection` plants two Cattails on free
  water cells when the spawn list has a balloon zombie.  (Used live on 4-3
  and 4-4; on the fog default lineup the only free water cells are column 8.)
- **A lost level** was reported as cleared (any ui other than 3 counted as a
  win).  ui 4 is now `level_lost`.  (Offline tests only; the value 4 is from
  the community source's scene enum, not read from the exe.)

### The crash after 4-4

`AwardScreen::StartButtonPressed` (`0x40A310`) was called from the injected
thread, did not return within 5 s, and the game showed "Fatal Error!".  The
function's own code explains it.  In Adventure it branches on
`PlayerInfo.level`, which already holds the *next* level:

| next level | after | what Continue does |
|---|---|---|
| 15 | 2-4 | opens a screen (`0x454EC0`) and waits in its `WaitForResult` |
| 25 | 3-4 | shop: `StoreScreen::SetupForIntro(0x12D)`, then `WaitForResult` |
| 35 | 4-4 | shop: `StoreScreen::SetupForIntro(0x259)`, then `WaitForResult` |
| 42 | 5-1 | shop: `StoreScreen::SetupForIntro(0xC1C)`, then `WaitForResult` |
| 45 | 5-4 | `PreNewGame(0x2B)` + `ZenGarden::SetupForZenTutorial` |
| 1, Adventure finished | 5-10 | `ShowAwardScreen(1, 0)` |
| anything else | | `PreNewGame(0, 0)`: the next level |

`WaitForResult` (vtable `+300`) is a message loop inside the call, so run
from the injected thread it does not return.  The game's own crash report
(pasted by the user) shows what it did instead:

- the faulting thread (`5AF8`) was not the primary thread (`5784`);
- the bottom frame returns to `0x40A524`, the instruction after
  `call [vtable+0x12C]` at `0x40A522` in `AwardScreen::StartButtonPressed`;
- above it: `0x55CA10` -> `0x5DD270` -> `0x5DCA10` ->
  `SexyAppBase::DrawDirtyStuff` -> `0x54F1E0` -> `0x54DE80` ->
  `StoreScreen::Draw` -> `Graphics::DrawImage` -> `0x58A260` ->
  `0x56D360` -> `TextureData::Blt` -> access violation in
  `D3DIM700.DLL`.

So the shop's wait loop was running on the injected thread and died drawing
the shop through Direct3D from that thread.  (An earlier note here guessed
that the crash came when the 5 s timeout released the main loop; the report
shows the injected thread itself faulting while drawing.)

`MainMenu.award_continue` now refuses at those levels (`AwardNeedsUser`,
`menu.AWARD_FOLLOWUPS`) before injecting anything, and the campaign stops
with "奖励界面要手动点过去".  A person clicks Continue and the screen that
follows; the next run carries on from wherever that leaves the game.

The profile had already been written when the crash came: the file on disk
said level 35 and the coins of the 4-4 result.  Whether the taco trade in the
shop intro is lost by skipping it was not checked.

## 7. Third session, same day: 4-5 .. 5-5 with the cannon lineup

| level | time | fire pairs | what happened |
|---|---|---|---|
| 4-5 | 106 s | - | Vasebreaker: three boards; first run stalled after board one, second run cleared (45 vases) |
| 4-6 .. 4-10 | 158 / 284 / 140 / 234 / 253 s | 17 / 31 / 15 / 26 / 28 | one batch, no cannon lost |
| 5-1 | 134 s | 15 | lost once (a column-4 cannon gone, a Conehead walked in); cleared on the retry |
| 5-2 .. 5-4 | 256 / 252 / 355 s | 29 / 28 / 40 | cleared, one shell each aimed at a leak |
| 5-5 | 365 s | 17 | **lost**: Bungee Blitz |

- **Vasebreaker boards**: when a board is cleared the game wipes the lawn and
  sets up new vases.  The fire loop's `restage` puts the lineup back and opens
  them.  (Confirmed live on 4-5.)
- **Roof**: `_reinforce_lineup` trades the lineup's Sunflowers and Ice-shrooms
  for Umbrella Leaves and Winter Melons; with fewer pairs the shells are
  spaced evenly (`spacing()`); a shell is aimed at a zombie that got past the
  blast zone (`_leak_targets`).  (Reinforcement and leak aiming confirmed live
  on 5-1 .. 5-4; even spacing with fewer pairs only offline.)
- **Shop / Zen Garden after 5-1 and 5-4**: the campaign stopped with
  "奖励界面要手动点过去" and a person clicked through, as designed.
- **5-5, Bungee Blitz**: every zombie is dropped onto the lawn by a bungee.
  Seven of the eight cannons were eaten (`cannons_lost` in the report); 13 of
  the 17 fires were leak shots.  A shell takes 3.7 s to land, so chasing
  zombies that land next to a cannon does not work.  A Gloom-shroom carpet
  (`_gloom_carpet`) was written for this level and has **not** been run live:
  the user asked for the brute mode below instead.

## 8. Brute mode: clear a level without playing it

User, 2026-12-09: "就不能更暴力一点，推关每波僵尸一出来直接代码杀了得了".
`Campaign(brute=True)` / `pvztools campaign N --brute` plants nothing and
fires nothing.  Every 0.1 s it marks every zombie as dying
(`cheats.kill_zombies()`, the toolkit write: zombie `+0x28` = 3) and cuts the
wait for the next wave to 10 cs (`cheats.hurry_wave()`).

Read from the GOTY 1096 exe for this:

- **What the mark does.**  `Zombie::Update` (`0x53F850`) switches on the phase
  at `+0x28`: 2 counts `+0x68` down and then dies, 3 goes to `0x548A50`,
  1 to `Zombie::UpdateDeath`.  `0x548A50` looks at the mower animation id
  (`+0x154`); with none attached (or once it has looped) it calls
  `Zombie::DropHead(0)`, the lost-arm routine, then the death routine
  `0x544FB0` and the loot routine `0x544C20`.  So a zombie written to phase 3
  dies on its next tick through the game's own code.  `DropHead` and the
  lost-arm routine return at once for types 12, 20, 22, 23, 25, 32 (Zamboni,
  Bungee, Catapult, Gargantuar, Zomboss, Giga-gargantuar).
- **The death routine `0x544FB0`** sets `dead` (`+0xEC`), calls
  `Zombie::TrySpawnLevelAward`, and then by type: 13 the bobsled team, 20 the
  bungee (`0x544F30`: lets go of its plant and kills the zombie it carries,
  `+0xF0`, if that one is still alive), 25 Zomboss (`0x54B230`: removes the
  fire/ice ball, fades the music, kills every other zombie with loot).
- **`Zombie::TrySpawnLevelAward` `0x544900`** refuses when the zombie is not
  on the board (`from_wave` -2 / -3), the award is already out
  (`board+0x5624`), a fade or the next-stage counter is running, or the level
  is complete.  Then: on the final boss level the zombie must be type 25; on
  the Vasebreaker level `0x42D2E0` (no vases, no zombies) must hold;
  otherwise `current wave (board+0x5594) >= wave count (board+0x557C)` and no
  enemy zombie on screen (`0x40BFF0`).  Whack a Zombie additionally wants
  the wave countdown (`board+0x55B4`) at zero.  It then sets
  `board+0x5624`, `LawnApp+0x9A8 = 1` and drops the award.
- **Which award** (Adventure, first play-through): level 4 shovel (coin 9),
  14 almanac (10), 24 car keys (11), 34 taco (14), 44 watering can (13),
  9 / 19 / 29 / 39 / 49 a note (15), 50 the silver sunflower trophy (21;
  money bag 18 once Adventure is finished), every other level the seed packet
  (7).  From Zomboss the coin gets motion 6 instead of 3.
- **Wave countdown.**  `Board::UpdateZombieSpawning` (`0x4171F0`) returns
  early while `board+0x559C` is 1, 2, 3 or 13 (the tutorial states), once the
  award is out, or after the last wave.  Otherwise it decrements
  `board+0x55B4`; when that is above 200, more than 400 cs have passed since
  the wave and the wave's health is at or below the threshold
  (`board+0x55AC`), it sets it to 200; at exactly 5 it either announces the
  wave or, before a flag wave, sets the huge-wave counter (`board+0x55BC`) to
  750 and returns; at 0 it spawns.  The huge-wave counter, when it reaches 0,
  sets the countdown to 1.  Hence `hurry_wave` writes a value above 5 and
  leaves a running huge-wave counter alone.

Limits, by reading only: levels whose spawning is not the plain countdown
(2-5 Whack a Zombie, 4-5 Vasebreaker, 5-10) keep their timer; the tutorial
levels that hold spawning back until something is planted are not handled;
brute is refused outside Adventure (in I, Zombie the zombies are the
player's).

### Coins (added the same night)

`PlayerInfo+0x54` counts coins in units of $10.  The game's own cap is 99,999
units ($999,990): `Board::CompleteEndLevelSequenceForSaving` (`0x40F740`)
adds each coin's value and then clamps (`>= 100000 -> 99999`, `< 0 -> 0`).
`Writer.set_money` / `Game.money` / `pvztools mod money <n|max> --write
--savedata --yes` write that field and refuse anything above the cap or not
a multiple of 10.  It is save data, so it needs the separate `savedata`
grant (`pvz.attach(write=True, savedata=True)`), and it works on the main
menu.  Live 2026-12-09 23:35, at the user's request ("帮我修改一下金币到最大。
我要买东西"): $3,090 -> $999,990 on the main menu, read back by a second,
read-only attach.  The file on disk changes when the game next saves.

### What *Let's Rock!* asks before it starts (read 2026-12-10, after a deadlock)

`SeedChooserScreen::OnStartButton` (`0x493C70`) opens a modal Yes / Re-pick
box in these cases, in this order; `PickedPlantType` is `0x495330`:

| case | condition |
|---|---|
| Seeing Stars (mode 22) | no Starfruit |
| Adventure, first play-through, level 11 | no Puff-shroom |
| no sun | none of Sunflower / Twin Sunflower / Sun-shroom, **not a Survival repick**, mode is not Last Stand (31) |
| pool (asked only when the sun box did not come up) | scene 2 or 3, none of Lily Pad / Sea-shroom / Tangle Kelp, **not a Survival repick** |
| roof | scene 4 or 5, no Flower Pot, and more conditions on the profile |
| Art Challenge Wall-nut (36), Sunflower (40) | their plants missing |
| flyers | a Balloon Zombie (16) anywhere in the spawn list, no Cattail / Cactus on the lawn, none of Cattail / Cactus / Blover picked |
| upgrades | `0x493A90` per upgrade plant without its base -- but it returns at once in every Survival mode (1..15) |

"Survival repick" is `CutScene::IsSurvivalRepick` (`0x43ECC0`): mode 1..15,
`[board+0x178]+0x6C` (rounds completed, the field `endless_round` writes)
above zero, and game scene 2.  So the **first** chooser of a new Survival game
still asks the sun and pool questions.

`MemoryChooser.missing_for_start` treated every Survival chooser as a repick.
Live 2026-12-10: a new Survival: Endless game, ten hand-picked seeds without a
sun producer, `chooser_start` called remotely -- the box opened inside the
call, the 5 s timeout released the main loop, and the injected thread
(waiting, "UserRequest") and the main thread (waiting) blocked each other.
The process stayed alive, not responding, CPU 0; it had to be closed.  The
same class of accident as the award screen after 4-4.  Fixed:
`_survival_repick` reads the round counter, and when it cannot be read the
questions are assumed to apply.

Street preview, read the same night for episode 1: `CutScene::PlaceStreetZombies`
(`0x43E690`, one stack argument, `ret 4`) counts the types in the level's
spawn list (`board+0x6CC`, `board+0x557C` rows of 50), leaves out types 1 and
33, forces one type 10 on pool / fog scenes, and places about ten zombies in
proportion.  It returns at once when `cutscene+0x35` is set; the
`street_zombies_hack` patch turns that `jne` (`0F 85` at `0x43E6A2`) into
`jo`.  `Board::RemoveCutsceneZombies` (`0x411470`, board in EBX) kills the
zombies whose `from_wave` is -2.  `SpawnControl.refresh_preview` =
those two; first used live 2026-12-10 (takes 11 and 12), no trouble.

### Getting back into 5-5 (two more fixes)

- **"Try Again"**: twice a run sat on the GAME OVER dialog until its wait ran
  out (5 and 15 minutes) because nobody was at the keyboard.
  `Campaign(click_try_again=True)` posts a mouse click on the button
  (`TRY_AGAIN_POINT`, measured on a screenshot: the button spans x 290-494,
  y 348-386 of the 800x600 picture).  Live: the first click, through the
  window's ordinary logical-to-physical mapping, left the lost screen.  That
  also settles the mapping on this machine: the game window reports 144 dpi,
  the controller process 96, and `lParam` has to be in the controller's
  space (533x400), as `GameWindow.ratio_calibration` assumes.
  (A hover test could not tell: with the real cursor outside the window a
  posted `WM_MOUSEMOVE` leaves no visible hover state.)
- **Long Crazy Dave talk**: restarting 5-5 replays its intro talk.  After ten
  skips it was still up, on line 1311, and the campaign stopped with the
  level not started.  `cutscene.MAX_DIALOG_STEPS` is 40 now.  (Confirmed
  live: the next run skipped the rest and the level started.)

### Live result

| level | time incl. chooser and award | waves | zombies marked | countdown cuts | result |
|---|---|---|---|---|---|
| 5-5 | 32 s (own run) | 20 | 164 | 20 | cleared; award collected; next chooser reached |
| 5-6 | 29 s | 20 | 65 | 20 | cleared |
| 5-7 | 41 s | 30 | 123 | 30 | cleared |
| 5-8 | 33 s | 20 | 63 | 20 | cleared |
| 5-9 | 40 s | 30 | 103 | 30 | cleared; the note collected |
| 5-10 | 26 s | - | 1 | 0 | cleared: Zomboss marked 3 cs into the level |

5-6 .. 5-10 were one run of 168 s.  Every level took one kill pass per wave.
From the event logs: ordinary waves came 10-12 cs apart, each flag wave
waited its 7.5 s announcement, and the last wave was marked in one pass
(35 zombies on 5-5).

**Zomboss** (first live test of the reading above): one write, the level
reported complete, the collector picked up the silver sunflower trophy
(coin 21) and three diamonds, and the game went on to its "Achievements"
screen, still responding.  The death animation is skipped.  The profile
then read level 1, play-through count 1, on disk as well.

The campaign stopped there as designed (`AWARD_FOLLOWUP_ENDING`): the
screens after 5-10 are left to a person.

### Side effect: "did not use X" achievements

The profile's achievement byte 14 flipped during 5-5.  The level-completion
routine `0x41F200` explains it (ids read from the disassembly, the name in
brackets is my match of the condition to the public achievement list):

| id | condition at level completion |
|---|---|
| 16 | every one of the 20 mini-game flags set [Beyond the Grave] |
| 0 | Adventure, level 50 [Home Lawn Security] |
| 7 | scene 2 (pool, day) and `board+0x5784` == 0 [Don't Pea in the Pool] |
| 9 | scene 4 or 5 (roof), no conveyor, `board+0x5785` == 0 [Grounded] |
| 15 | scene 1, 3, 5, 6 or 8, not `0x459020`, `board+0x5791` == 0 [No Fungus Among Us] |
| 14 | any other scene and `board+0x5790` != 0 [Good Morning] |

Only Adventure, Survival and puzzle modes get past the mode test for the last
four.  A level cleared with nothing planted leaves all four flags in the
state that earns the achievement, so brute mode hands them out: byte 14
flipped on 5-5 (day), and bytes 0, 9 and 15 during the run 5-6 .. 5-10
(9 on an ordinary roof level, 15 and 0 on the night boss level).  The game's
own "Achievements" screen after 5-10 named two of them: "Home Lawn Security
Earned! Complete Adventure Mode." and "No Fungus Among Us Earned! Complete a
nighttime level without planting any Mushrooms." -- so ids 0 and 15 are
confirmed by the game; 9 and 14 are still my match.  The user's rule for
runs that are not recorded is not to block achievements; a brute run that
should leave the Steam account alone needs the `no_achievements` patch.  Ids at the other call sites: 1 `AwardScreen` (also given from the
profile at the main menu), 2 `Challenge::IZombieInitLevel`,
3 `Challenge::ScaryPotterPopulate`, 4 and 5 `Plant::DoSpecial`,
6 `StoreScreen::PurchaseItem`, 10 `Board::AddZombieInRow`,
18 `Challenge::TreeOfWisdomGrow`, 19 `0x41E6F0`, 20 `0x5444E0`.
The profile bytes at `PlayerInfo+0x24` are indexed by the same ids.


## 10. Survival stage switch, the pool ambush counter, warning boxes by keyboard (GOTY 1.2.0.1096, 2026-12-10)

Found while re-recording Survival: Endless footage. Addresses are from the GOTY exe; "observed" means measured on the live game that night.

**The stage switch is one function and `game_ui` changes in the middle of it.** When a Survival stage ends the game goes back to the seed chooser: it sets the scene to 2, picks the next stage's waves, and places the street preview (`CutScene::PlaceStreetZombies` 0x43E690), all in one call on the main thread. `PlaceStreetZombies` counts the spawn list by type and at 0x43EBF3 divides by the total (`idiv dword ptr [esp+0x10]`). On pool / fog it adds one ducky-tube zombie (type 10) that is not in the total. So an empty list gives 1 x 10 / 0.

Observed: a script that waited for `game_ui == 2` and then cleared the spawn list at once (plain memory write, to re-roll it) crashed the game: `Integer Divide by Zero at 0043EBF3`, main thread, ESI = 10, ECX = 1. Rule: `game_ui == 2` is not "the chooser is ready". Wait for `Cutscene.wait_ready_for_chooser()` before writing anything the chooser reads, or do not write.

**`board+0x558C` is the "rise from the pool / graves" counter.** `Board::UpdateZombieSpawning` 0x4171F0 decrements it and at 0 calls `Board::SpawnZombiesFromGraves` 0x4161F0. The exe has exactly two writes: `= 200` (where the last wave is spawned) and the decrement. Nothing resets it when a stage ends.

Observed: if the stage ends within 2 s of the last wave (all zombies killed by code), the rest of the count carries over, and about 1.5 s into the next stage three zombies (types 0 / 2 / 4) come up in the pool at x = 575 / 655 with `from_wave` 0: 53 zombies on the lawn against 50 in the list. Write 0 to it on the ready chooser before a recorded take.

**How a Survival stage ends.** In `UpdateZombieSpawning`: once `wave == num_waves` in a Survival mode that is not the final stage, the countdown keeps running and `Board::FadeOutLevel` 0x40F860 is called when it reaches 0. Observed: the stage also ends earlier, about 5.2 game seconds after the last zombie dies (white text, then the chooser).

**The wave before a flag wave waits for its zombies to die.** Observed with a P4 track that fires one pair per wave: wave 9 -> 10 took 28.2 s and wave 19 -> 20 took 52.45 s (= 45 s + the 7.5 s announcement) because one Gargantuar outlived the pair. I did not read the code that sets that countdown; the 45 s is from the measurement. The fix on the track side is a second pair on waves 9, 19 and 20 at "landing + one wave length" (`track_p4_full.pvzt` in the video project).

**Warning boxes take keys.** The dialog key handler at 0x45D520: key 0x20 / 0x0D / 0x79 / 0x59 (Space, Enter, F10, Y) presses button 1000 (YES); 0x1B / 0x6E / 0x4E (Esc, numpad ".", N) presses 1001 (NO) when the dialog has one. Skipped when the field at +0x158 is 3.

Observed: new Survival: Endless game, bank = the first ten seeds (no pool plant). A posted click on Let's Rock opened the pool warning; a posted `WM_KEYDOWN` 'Y' closed it and the level started. No remote call is involved, so nothing can hang, and the button position does not need to be known.