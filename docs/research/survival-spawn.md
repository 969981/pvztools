# How a Survival round's spawn list is built (GOTY 1.2.0.1096)

Read from the Steam GOTY exe and checked on the live game on 2026-12-07 and 2026-12-10. "Stage" is the number of completed
rounds (`Challenge::mSurvivalStage`, `[board+0x178]+0x6C`); flags = 2 x stage in Survival: Endless. Type ids are the game's
(0 regular ... 32 Giga-gargantuar, 33 the GOTY-only "Zombatar flag zombie").

## 1. Which types a round may use

`Challenge::InitZombieWaves` (0x4293C0) in Survival modes (1..15):

- **Stage 0 is fixed, not drawn.** Normal Survival (modes 1..5): types 0 and 2. Hard / Endless: types 0, 2 and 4
  (0x4295E8 sets the three flags and leaves).
- **Stage >= 1** calls 0x429210:
  - seed = `Board::GetLevelRandSeed` (0x40D550) = `[PlayerInfo+0x20]` + `[Board+0x5634]` + stage x 101 + game mode;
  - a local `MTRand` (seeding 0x5FD5B0, generator 0x5FD690: plain MT19937, seed 0 replaced by 4357, output masked to 31 bits,
    `Next(n)` = output mod n);
  - type 0 is always on; `Next(5) == 0` turns on newspaper (5), otherwise conehead (2);
  - then min(stage + 1, 9) more types: draw `Next(34)` and redraw when the type is already on or not acceptable.
- Not acceptable: snorkel / dolphin (11, 14) outside pool and fog; digger / dancer (17, 8) on the roof scenes; zomboni (12) with
  gravestones; bungee (20) unless on a roof scene or in an Endless mode; Gargantuar / zomboni (23, 12) while flags <= 3;
  Giga (32) while flags <= 9; in normal Survival anything >= 12; and always 13 (bobsled), 9 (backup dancer), 24 (imp),
  10 (ducky tube), 19 (yeti), 26-31 (ZomBotany heads).
- The flag zombie (1), Zomboss (25) and type 33 are acceptable. Their pick weight is 0, so they never get into a wave: a drawn
  one only uses up a slot.
- `[Board+0x5634]`: the Board constructor copies `[LawnApp+0x990]` (the app's time-based seed) and, in Survival modes, replaces
  it with one output of the global generator (0x6052E0). The value is written into the saved game (same value at file offset
  21708 of four saves of one run).

**Checks.** (a) One run recorded on 2026-12-10: the value stored in its save reproduces the types the game itself picked for
stages 1, 51 and 501 (4, 11 and 11 types). (b) A new run the same night: the types of 52 stages (0-40, 45, 50, 51, 55, 60, 70,
80, 100, 150, 250, 500) were computed from the seed read out of memory and written to a file; the game was then made to pick
each stage itself (`Board::InitZombieWaves` at the chooser): 52 of 52 identical. (c) Four new Endless games: stage 0 was
0, 2, 4 every time. The model ships as `pvztools.schema.survival_spawn` (`level_seed`, `pick_types`, `wave_budget`) since
0.3.1; its tests use the run of check (b).

## 2. How many zombies a wave gets

`Board::PickZombieWaves` (0x40C7D0) and the picker 0x410DE0:

- Budget ("points") of wave w (0-based): stage 0: w / 3 + 1; later stages: (20 x stage + w) x 2 / 5 + 1 (integer division).
  Flag waves (w = 9, 19): budget x 2.5 (truncated), and the wave starts with min(budget, 8) regular zombies and one flag
  zombie, which are paid for like any other.
- Each pick costs the type's value; a type can be picked only while its value <= the points left. Picking goes on until the
  points are gone or the wave has 50 zombies.
- Values (definition table at 0x723B18, 28 bytes per type: value at +8, first wave at +0x10, weight at +0x14):

  | value | types |
  |---|---|
  | 1 | regular, flag, backup dancer, ducky tube |
  | 2 | conehead, pole vaulter, newspaper, balloon |
  | 3 | snorkel, bobsled, dolphin rider, jack-in-the-box, bungee |
  | 4 | buckethead, screen door, digger, pogo, yeti, ladder |
  | 5 | dancer, catapult |
  | 7 | football, zomboni |
  | 10 | Gargantuar, Giga-gargantuar, imp, Zomboss |

- **The bungee is not checked against the points left** in Endless flag waves (the branch for type 20 jumps over both the
  first-wave test and the value test), so such a wave can end 1 or 2 points over budget.
- First allowed wave (table): 5 for pole vaulter, screen door, football, dancer; 10 for snorkel ... catapult; 15 for both
  Gargantuars; 1 for the rest. In Endless modes it is reduced by round(15 x (flags - 18) / 32), clamped to 0..15, never below 1.
- Weights (table): regular 4000, conehead 4000, pole vaulter 2000, buckethead 3000, newspaper 1000, screen door 3500,
  football 2000, dancer 1000, snorkel 2000, zomboni 2000, dolphin 1500, jack 1000, balloon 2000, digger 1000, pogo 1000,
  bungee 1000, ladder 1000, catapult 1500, Gargantuar 1500, Giga 6000. In Survival: regular falls linearly to 1/10 and conehead
  to 1/4 between 10 and 50 flags; Gargantuar and zomboni are limited per wave (2 at 10 flags -> 50 at 50 flags); the Giga is
  limited per flag wave (1 at 14 flags -> 50 at 100) and, in normal waves, by a running total over the round (1 at 10 flags ->
  50 at 110) with its weight fixed at 1000.

**Checks.** (a) 3,000 lists scanned on 2026-12-07: in all 625 rounds where no wave reached 50 zombies the values add up to
exactly the sum of the budgets. (b) 2026-12-10, per wave: 1,632 waves under 50 zombies, all exact except 3 flag waves that were
1 over. (c) With the types forced to regular + conehead + bungee, 24 of 129 uncapped flag waves were 1 or 2 over and each of
them ended with a bungee; with buckethead instead of bungee, 0 of 204. (d) First allowed wave: 18 stages x 10 types, every
cell equal to the formula. (e) Regular : conehead ratio in normal waves against flags stays within 0.004 of the weight curve from 20
flags on (model 0.488 / 0.468 / 0.426 / 0.286 at 20 / 30 / 40 / >= 50 flags; measured 0.491 / 0.465 / 0.426 / 0.282-0.290).

A note on an older remark: the "weights stop at 50 flags" rule had looked wrong because the composition of a fixed type set
still changes between 50 and 100 flags (more Gargantuars). That change comes from the budget: at 50 flags a wave of ten mixed
types still runs out of points (about 201) before it reaches 50 zombies, and expensive types cannot be bought near the end;
by 100 flags (401 points) the 50-zombie cap ends every wave first.

## 3. The street preview

`CutScene::PlaceStreetZombies` (0x43E690) counts the spawn list by type and places about ten zombies in proportion; types 1 and
33 are skipped and one ducky tube is added on pool / fog. Checked on five stages on 2026-12-10 and on four recorded takes:
street types = list types without the flag zombie, plus the ducky tube. It divides by the list total at 0x43EBF3, so it must
never run on an empty list (see `adventure-levels.md` section 10).
## Addendum, 2026-12-10 afternoon (third run; board seed 513424215)

Recorded while filming (takes 21-23).

- **Types.** Stages 1-12, 13-40, 50, 100 and 500 (43 stages) were predicted from the seed, written to a file, and only then
  rolled by the game (`Board::InitZombieWaves` at the ready seed chooser). 43 of 43 matched, on two separate passes.
- **Street preview.** On all 46 rolls the preview types were the list's types minus the flag zombie plus one ducky-tube zombie.
- **List against what entered.** Two natural rounds were played with the list read before Let's Rock: stage 1 (195 zombies)
  and stage 5 (400 zombies). Per wave and per type, what entered equals the list, in all 40 waves. Waves cleared by code were
  counted just before clearing (largest number alive at once per wave and type; a wave spawns in one tick).
- **Budget.** In those 40 waves the sum of the type values equals the budget formula of section 2 exactly (no bungees in
  either round).
- **Wave length at low stages.** At stage 5 the plants alone often take a wave below its refresh threshold before the cobs
  land: 6 of 16 waves refreshed before 869 cs (shortest 748 cs), and 10 of the 32 P4 cobs had to wait for reload (33 to
  398 cs late). No plant was lost. Anything that assumes an 869 cs wave is only right at high flag counts.

### Jack-in-the-box timer (formula and speed read from the exe; the timings derived from them are not measured)

`Zombie::ZombieInitialize` (0x536B00), type 15: distance = 450 + Rand(300); if Rand(20) == 0 the distance is divided by 3;
phase counter = (int)(distance / velocity) x 2 (instructions from 0x53757D). The velocity is `RandRangeFloat(0.66, 0.68)` for types 7, 11 and 15 (0x539270; read on 2027-01-01), so the counter is 440-754 for the one-in-twenty early jack and 1322-2268 otherwise; when it runs out `Zombie::UpdateZombieJackInTheBox` (0x53B2D0) plays the pop for 110 cs before the blast (`timing.JACK_OPEN_EARLY` / `JACK_OPEN_NORMAL` / `JACK_POP_CS`). This puts a normal jack's box 13-23 s after it
spawns, later than a P4 cob (lands at 669 cs), and the one-in-twenty early jack 4.4-7.6 s after it spawns, around columns 7-8,
within reach of a column-7 spikerock and of cobs on columns 5-6. The 3C eight-cob lineup has no answer to it, so the filming
script (`shot_v2.py --max-jack`) rerolls the wave list until few jacks fall in the waves it will play.
## Addendum, 2026-12-15: the final wave's extra zombies, and the ice that stops them

Read from the exe and checked with two full Survival: Endless rounds (classic twelve-cannon lineup, P6, stage 50).

- **When.** Spawning the last wave of a round (0x416400) sets `board+0x558C = 200`; `Board::UpdateZombieSpawning` (0x4171F0)
  counts it down once per tick and at 0 calls 0x4161F0, which picks by background: pool / fog -> three zombies rise from the
  water (0x415E30), roof / moon -> the bungee airdrop (0x416140).  So the "coral trio" comes **exactly 200 cs after the last
  wave**, once per round.  Measured: +200 (the zombies were first seen rising 205 cs after the wave, at 10 cs sampling).
- **Where.** 0x415E30 draws from the 8 cells of rows 3-4 x columns 6-9 (equal weight, no cell twice); Survival: Endless gets 3.
  This round: (3,6) (3,7) (4,8).
- **The only check.** Both 0x415E30 and 0x416140 start with `if (board+0x5630 < 1)`; the countdown does not retry.  An
  Ice-shroom going off (0x46C870) sets `board+0x5630 = 300` and `Board::UpdateGame` counts it down, so ice that takes effect
  within the 300 cs before that tick cancels the whole batch.  Measured: ice gone between 16517 and 16526, last wave at 16619,
  nothing rose at 16819; the same round without ice had three rise, eat through row 3 and end the game.
  The water does **not** look frozen on screen.
- **P6 wave length.** Cobs landing 341 cs after the refresh gave 600-602 cs ordinary waves (882 for wave 10 with the
  682 landing); 46 of 46 cobs fired on time, none waited for reload (a cannon fires every sixth wave, about 3606 cs > 3475).
  The true minimum is **601**, not 600: in 0x4171F0 the countdown is decremented first and the health check needs
  `start - countdown > 400` (strictly), so the earliest clamp to 200 is on tick 401 and the wave comes on tick 601
  (`WAVE_MIN_LEN`).  The 600 / 602 readings are the logger's +-1: it polls memory from outside the game and reads the
  clock and the wave number at slightly different moments.  Use the exe for tick-exact rules and measurements only to agree
  within one tick.
- **pvztools bug found here.** The remote backend's `put_plant` wakes day mushrooms, so an Ice-shroom planted at
  `effect - 299` for its coffee bean went off 100 cs after planting instead.  Fixed: the executor now plants a mushroom
  that has its own coffee bean asleep (`plant_card(..., asleep=True)`).  Confirmed on a round recorded after the fix
  (take91 of the video workspace): the ice took effect 299 cs after its coffee bean.

## Addendum, 2026-12-31: timings measured on the recorded rounds

From the logger's records (zombies sampled every 10 cs) of Survival: Endless rounds at 100 flags or more; pool unless noted.
These are measurements, not program constants; they agree with the exe where the exe was read.

- **Flag waves do not spawn later.** The zombies of waves 10 and 20 are first seen 1-8 cs after the refresh (652 zombies in
  7 rounds), ordinary waves 0-9 cs (6615 zombies).  Only the place differs: median x 842 against 804.  The old rule "flag
  wave = ordinary landing + 341" was therefore wrong for late landings.  Played on flag waves: 669 (P4, two rounds), 495
  (roof P5), 682 (P6, two rounds), 300 (fog eight-cob).  With 1010 (= 669 + 341) the cobs missed the bungees, which are on
  the ground from about 380 to 810 cs after the refresh.  `expand.huge_wave_cob_effect` now keeps a landing of 495 or later
  and moves an earlier one to 682.
- **Backup dancers** first appear 341-396 cs after the refresh in ordinary waves (918 dancers) and from 342 on in flag waves
  (54): the 342 of the reader's table (`schema.threats`) holds.
- **Dolphin riders** dive 137-350 cs after the refresh (flag waves 248-401) and cannot be hit for about 290 cs.
- **A bungee** of an ordinary wave is in the air until about 383 cs after the refresh and on the ground until about 678.
- **Card pre-charge.** `SeedPacket::SetPacketType` (0x4981D0) starts 5000-class cards at 3500 and 3000-class cards at 2000
  -- but not in a Survival round after the first: it tests `[[board+0x178]+0x6C] >= 1` and skips the pre-charge, so every
  card is ready when such a round starts (`timing.CARD_PRECHARGE`).
- **Crater and ladders** (exe): a doom's crater timer is 18000 (`timing.DOOM_CRATER_CS`).  An explosion takes the ladders
  around the cell its centre is in -- cherry and cob 1 cell each way, doom 3 (`Board::KillAllZombiesInRadius`, 0x421460, the
  grid-item loop); a jalapeno burns every ladder on its row (0x46C900).  The track linter warns about both
  (`CRATER_BLOCKED`, `LADDER_LOST`).
