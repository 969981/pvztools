---
name: pvztools
description: Drive Plants vs. Zombies (PvZ1, Windows) with the pvztools Python package - read a running game, place a lineup, write / lint / run a cob-cannon track (轨道), pick cards, play a level or Survival Endless round. Use when the user mentions pvztools, a PvZ track or rhythm (P4 / P6 / ch6, `.pvzt`), an endless lineup (八炮 / 十炮 / 无炮), cob timing, or asks to automate / read / modify the running game. 用 pvztools 驱动植物大战僵尸一代：读游戏状态、布阵、写轨道并检查和执行、选卡、打一关或一轮无尽。用户提到 pvztools、轨道、节奏（P4 / P6）、无尽阵型、炮的时机，或者要自动打、读取、修改正在运行的游戏时用。
---

# Driving PvZ with pvztools

中文版: [SKILL.zh-CN.md](SKILL.zh-CN.md). Same content; there is no need to read both. Answer the user in the language they write in.

The pvztools package is a Python library and a command line (`pvztools ...`) for the original Plants vs. Zombies on Windows.
This file ships inside the package, so it describes the version that is installed (`pvztools --version`).
Every command has `--help`; `PVZTOOLS_LANG=en` or `zh` picks the language of the messages.

Two kinds of work, keep them apart:

- **Offline** - tracks, lineups, timing numbers. No game needed, nothing can go wrong. Do as much as possible here.
- **Live** - a running game. Read-only is always safe. Anything that changes the game needs the user's go-ahead first (see "Permissions").

## 1. Offline: tracks and lineups

Time is in **cs** (centiseconds = game ticks, 100 per second), counted from the moment a wave appears ("refresh").

A track in shorthand, one cycle of waves, lengths in brackets:

```
P4: PP|PP|PP|PP (869|869|869|869)
```

The same thing wave by wave (`.pvzt`), with explicit landing times and cells (`@ rows column`, `25` = rows 2 and 5):

```
scene: PE
w1~8, 11~18 len 869
  PP 669 @ 25 9
w9, 19 len 1738
  PP 669 @ 25 9 ; PP 1538 @ 25 9
w10 len 869
  PP 669 @ 25 9
w20 len 5500
  PP 669 @ 25 9
  I 100 @ 1 1
```

Symbols: `P` cob, `PP` a pair, `I` ice, `N` doom, `A` cherry, `A'` or `J` jalapeno, `a` or `W` squash, `C` / `c` fodder, a trailing `'` on `I` / `N` = the Imitater copy. Scenes: `DE NE PE FE RE ME` (day, night, pool, fog, roof, moon).

```
pvztools track lint my.pvzt            # exit 2 on errors; read every warning
pvztools track expand my.pvzt --scene PE --cobs 11,21,51,61,13,23,53,63
pvztools track parse "P6: PP|PP|PP|PP|PP|PP (601|601|601|601|601|601)"
pvztools lineup show 3C八炮            # by name or index; 363 catalogue lineups + a few extras from index 1000
pvztools lineup decode <code>
```

`expand` shows, per action, the landing time (`effect`) and when it must be issued (`operation`), and which cannon fires. **Always lint and expand before running a track live, and take numbers from their output, not from memory.**

Lint warnings that matter in play: `COB_CD` / `CARD_CD` (something is reused before it is ready), `CRATER_BLOCKED` (a doom crater blocks its cell for 18000 cs), `LADDER_LOST` (a blast takes ladders of the lineup; only checked when the track has a `lineup:` header), `POOL_NEEDS_LILY`, `ICE_DAY_NEEDS_COFFEE`.

Numbers read from the game program (GOTY 1.2.0.1096) - use these, do not invent others:

| What | cs |
|---|---|
| Shortest possible wave | 601 |
| Cob cannon: fire to ready again | 3475 |
| Cob flight: land rows / water rows / roof | 373 / 378 / 387 |
| A wave of length L needs its activating cobs to land at | max(341, L - 200) |
| Ice and doom take effect after planting: night / day (day = after the coffee bean) | 100 / 299 |
| Cherry, jalapeno / squash | 100 / 182 |
| An Imitater card turns into its plant after | 320 more |
| Card cooldown classes (a card is usable again one tick later) | 750 / 3000 / 5000 |

Flag waves (10 and 20) spawn at the same moment as any other wave, only further right. Shorthand expansion keeps a landing of 495 or later and moves an earlier one to 682.

In Python the same things are `pvztools.schema.track` (`parse_pvzt`, `parse_shorthand`, `lint.lint`, `expand.expand`), `pvztools.schema.timing`, `pvztools.schema.threats`, `pvztools.data` (`load_all_lineups`), and `pvztools.schema.survival_spawn` (which zombie types a Survival round gets: `level_seed`, `pick_types`, `wave_budget`).

## 2. Live: look first

```
pvztools doctor        # which build, what is supported (FULL / READ_WRITE / READ_ONLY)
pvztools read all      # sun, wave, clock, plants, zombies, cards, spawn list - never writes
pvztools cobs          # each cannon and when it is ready
```

```python
import pvztools as pvz
game = pvz.attach()                    # read-only
game.ui_name, game.in_level, game.wave, game.clock, game.sun
game.plants, game.zombies, game.seeds, game.spawn
game.close()
```

Only the Steam GOTY build 1.2.0.1096 (English) has been run live end to end. Other builds have address tables or go through a signature scan; `doctor` says what works. Card picking in memory and menu navigation exist for that build only. The Unity "Replanted" backend (`pvztools unity`) is experimental.

## 3. Permissions

Nothing changes the game unless it is asked for explicitly. On the command line every change also needs `--yes`.

| Flag / `attach(...)` | Allows |
|---|---|
| (none) | reading |
| `--write` / `write=True` | memory writes (sun, cooldowns, speed) |
| `--patch` | code patches (restored when the session closes) |
| `--remote` / `remote=True` | calling the game's own functions from an injected thread: plant, shovel, place a lineup, fire cobs, pick cards. Implies write and patch |
| `--input` / `input=True` | mouse messages posted to the game window; writes no memory, plays by the game's rules |
| `--savedata` / `savedata=True` | writes to the player's profile (coins) |

**Before the first change in a session, tell the user what you are about to do and wait for a yes.** Adding `--yes` is the user's decision, not yours.

## 4. Live: place, rehearse, run

The game must be in a level (`game.ui_name`) for most of this.

```
pvztools lineup place 3C八炮 --remote --yes
pvztools track run my.pvzt --dry-run                 # waits for every action, does nothing: check the timing first
pvztools track run my.pvzt --remote --yes            # cannons fired on the exact tick
pvztools play --lineup 3C八炮 --track "P4: PP|PP|PP|PP (869|869|869|869)" --cob-col 8 --remote --yes
```

```python
game = pvz.attach(write=True, remote=True, input=True)
game.place_lineup("3C八炮")
report = game.run_track("my.pvzt", backend="remote")       # or dry_run=True
print(report.to_text())                                     # planned / observed / delta per action
report = game.play_level("3C八炮", "P4: PP|PP|PP|PP (869|869|869|869)", cob_col=8)
game.close()
```

`play` / `play_level` goes from the main menu or the seed chooser to the end of the level: cards, lineup, track, collecting sun and coins, the award screen. Read the report afterwards: a `cd-wait` row means a cannon was not ready at its planned tick and fired late.

Things to know about the two backends:

- **remote** plants for free and ignores cooldowns by default. `--pay` / `pay=True` makes a planting need its card in the bank, off cooldown, and enough sun, and charges both - use it when the run should look and behave like real play. On a roof a flower pot is put under a plant that has none.
- **input** posts clicks, so every rule of the game applies and the cursor / window matter (`pvztools window info | front | calibrate`).
- Cards: plant ids or names. `pvztools chooser pick 1 16 14 --yes` clicks the cards; with `--remote` it picks them in memory (`game.memory_chooser` in Python), which is also what `play --seeds ... --remote` uses. Only the memory chooser can pick the Imitater: write the plant's id + 49, `(plant, True)` in Python, or `模仿者寒冰菇` / `imitater:ice-shroom`. Imitater picking is new and has not yet been tried on a live game: watch the first use.

## 5. Rules for a live game

Each of these comes from a crash, a frozen game or a surprise on the user's account.

1. **One controller at a time.** A second controlling `attach` is refused. Do not work around it, and do not run two scripts against one game.
2. **The user is present for live runs.** Do not start repeated or long unattended runs; do not start a run nobody asked for.
3. **The game pauses when its window loses focus.** `pvztools mod background on --patch --yes` (or `game.cheats.background = True`) keeps it running; `play` does this itself. Tell the user not to park the mouse pointer over the game while recording.
4. **A dialog means stop.** If a call raises a dialog error (`ChooserDialogError`, `AwardNeedsUser`), or the game shows a box, a person has to click it. Never answer it with blind clicks or a retry. Some screens open another screen and wait inside the call (the shop after certain levels, the repick warning); the package refuses those it knows.
5. **If a remote call times out or says its thread may still be running, stop.** Report it; do not retry. `game.close()` restores every patch.
6. **Do not write right as the screen changes** (level to chooser, chooser to level). Wait until the new screen is ready; `play` and `campaign` already do.
7. **The user's account is real.** On the Steam build, states made by a modifier still earn achievements, and coins and records are saved. Before a run whose result the player did not earn, say so and offer `pvztools mod no-achievements on --patch --yes` (`game.cheats.no_achievements = True`). A level cleared with nothing planted earns the "did not use ..." achievements. Report afterwards what changed (coins, records, achievements).
8. **Suggest a copy of the save folder before long or risky runs.**
9. **Low flag counts are not 869.** Below about 100 flags the plants often end a wave early, so cannons may fire late waiting for reload; that is expected.
10. **Say what was verified and what was not.** A track that lints clean has not been played. One round proves little about anything random.

## 6. Quick answers

- "Is this track right?" - `track lint`, then `track expand` with the real cannon positions, and read both.
- "What is on the lawn / how long until the cannon is ready?" - `read`, `cobs`.
- "Put this lineup down" - `lineup show` first, then `lineup place ... --remote --yes` after the user agrees.
- "Play this level / round" - `play`; for Adventure levels in a row, `campaign N` (`--brute` clears levels without playing them: warn about achievements first).
- "Which zombies come next round?" (Survival) - `pvztools.schema.survival_spawn`; it needs the game's seed values, see the module docstring.
