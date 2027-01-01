---
name: pvztools
description: 用 pvztools 这个 Python 包驱动植物大战僵尸一代（Windows）：读正在运行的游戏、布阵、写轨道并检查和执行、选卡、打一关或一轮无尽。用户提到 pvztools、轨道、节奏（P4 / P6 / ch6、`.pvzt`）、无尽阵型（八炮 / 十炮 / 无炮）、炮的时机，或者要自动打、读取、修改正在运行的游戏时用。
---

# 用 pvztools 驱动植物大战僵尸

English: [SKILL.md](SKILL.md)。两份内容一样，不用都读。用户用什么语言就用什么语言回答。

pvztools 是一个 Python 包，也是一条命令（`pvztools ...`），对象是 Windows 上的植物大战僵尸一代。
这份说明随包一起发，讲的就是装着的这一版（`pvztools --version`）。
每条命令都有 `--help`；`PVZTOOLS_LANG=zh` 或 `en` 选提示的语言。

两类活，分开做：

- **离线**：轨道、阵型、时间数。不用开游戏，出不了事。能在这里做的都在这里做。
- **实机**：正在运行的游戏。只读永远安全。凡是会改游戏的，先得到用户同意（见「权限」）。

## 1. 离线：轨道和阵型

时间单位是 **cs**（厘秒 = 游戏的一拍，每秒 100 拍），从一波僵尸出现（「刷新」）那一刻算起。

速记写法，一个循环里的各波，括号里是波长：

```
P4: PP|PP|PP|PP (869|869|869|869)
```

同一套打法逐波写（`.pvzt`），写明落地时刻和落点（`@ 行 列`，`25` = 2 路和 5 路）：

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

符号：`P` 炮，`PP` 一对炮，`I` 冰，`N` 核，`A` 樱桃，`A'` 或 `J` 辣椒，`a` 或 `W` 窝瓜，`C` / `c` 垫材，`I` / `N` 后面加 `'` = 模仿者种的那一份。场地：`DE NE PE FE RE ME`（白天、黑夜、泳池、雾夜、屋顶、月夜）。

```
pvztools track lint my.pvzt            # 有错误时退出码 2；每条警告都要看
pvztools track expand my.pvzt --scene PE --cobs 11,21,51,61,13,23,53,63
pvztools track parse "P6: PP|PP|PP|PP|PP|PP (601|601|601|601|601|601)"
pvztools lineup show 3C八炮            # 按名字或编号；阵型库 363 套 + 另收的几套（编号 1000 起）
pvztools lineup decode <阵型码>
```

`expand` 对每个动作给出落地时刻（`effect`）、必须发出的时刻（`operation`）和用哪门炮。**实机跑之前一定先 lint 再 expand；要报数就用它们的输出，不要凭记忆。**

打起来真会出事的几条警告：`COB_CD` / `CARD_CD`（还没好就又用）、`CRATER_BLOCKED`（核坑占着那一格 18000 拍）、`LADDER_LOST`（爆炸会带走阵里的梯子；轨道有 `lineup:` 头才查）、`POOL_NEEDS_LILY`、`ICE_DAY_NEEDS_COFFEE`。

下面的数是从游戏程序里读出来的（年度版 1.2.0.1096），用这些，别自己编：

| 什么 | 拍 |
|---|---|
| 一波最短 | 601 |
| 玉米炮：发射到能再发 | 3475 |
| 炮弹飞行：陆路 / 水路 / 屋顶 | 373 / 378 / 387 |
| 要一波长 L，激活炮得在这时落地 | max(341, L − 200) |
| 冰和核种下后生效：夜里 / 白天（白天从咖啡豆算） | 100 / 299 |
| 樱桃、辣椒 / 窝瓜 | 100 / 182 |
| 模仿者卡变成本体还要 | 再加 320 |
| 卡片冷却三档（到点后下一拍才能用） | 750 / 3000 / 5000 |

旗帜波（第 10、20 波）和普通波同一时刻出怪，只是出生点更靠右。速记展开时，算出的落地在 495 及以后的不动，更早的改到 682。

Python 里对应的是 `pvztools.schema.track`（`parse_pvzt`、`parse_shorthand`、`lint.lint`、`expand.expand`）、`pvztools.schema.timing`、`pvztools.schema.threats`、`pvztools.data`（`load_all_lineups`），以及 `pvztools.schema.survival_spawn`（生存模式一轮出哪几种僵尸：`level_seed`、`pick_types`、`wave_budget`）。

## 2. 实机：先看

```
pvztools doctor        # 哪个版本、支持到哪一档（FULL / READ_WRITE / READ_ONLY）
pvztools read all      # 阳光、波数、时钟、植物、僵尸、卡槽、出怪表——只读，不写
pvztools cobs          # 每门炮和它什么时候好
```

```python
import pvztools as pvz
game = pvz.attach()                    # 只读
game.ui_name, game.in_level, game.wave, game.clock, game.sun
game.plants, game.zombies, game.seeds, game.spawn
game.close()
```

只有 Steam 年度版 1.2.0.1096（英文）在实机上从头到尾跑过。别的版本有地址表或者走特征扫描，能用到哪一步看 `doctor`。内存选卡和菜单跳转只有这一版有。Unity 的「重植版」后端（`pvztools unity`）是实验性的。

## 3. 权限

不明说就不会改游戏。命令行里每个改动还要加 `--yes`。

| 参数 / `attach(...)` | 允许 |
|---|---|
| （不加） | 读 |
| `--write` / `write=True` | 写内存（阳光、冷却、速度） |
| `--patch` | 代码补丁（会话结束时还原） |
| `--remote` / `remote=True` | 注入线程调用游戏自己的函数：种植、铲除、布阵、发炮、选卡。隐含 write 和 patch |
| `--input` / `input=True` | 往游戏窗口投递鼠标消息；不写内存，按游戏规则来 |
| `--savedata` / `savedata=True` | 写玩家存档（金币） |

**一次会话里第一次要改东西之前，告诉用户你要做什么，等他说好。** 加不加 `--yes` 是用户的决定，不是你的。

## 4. 实机：布阵、彩排、开跑

下面大多数操作要求游戏在关卡里（`game.ui_name`）。

```
pvztools lineup place 3C八炮 --remote --yes
pvztools track run my.pvzt --dry-run                 # 每个动作都等到点，但什么都不做：先看时间对不对
pvztools track run my.pvzt --remote --yes            # 炮卡着那一拍发
pvztools play --lineup 3C八炮 --track "P4: PP|PP|PP|PP (869|869|869|869)" --cob-col 8 --remote --yes
```

```python
game = pvz.attach(write=True, remote=True, input=True)
game.place_lineup("3C八炮")
report = game.run_track("my.pvzt", backend="remote")       # 或 dry_run=True
print(report.to_text())                                     # 每个动作的 计划 / 实际 / 差值
report = game.play_level("3C八炮", "P4: PP|PP|PP|PP (869|869|869|869)", cob_col=8)
game.close()
```

`play` / `play_level` 从主菜单或选卡界面一路打到关卡结束：选卡、布阵、按轨道打、收阳光和金币、过奖励界面。打完看报告：某一行标着 `cd-wait`，说明那门炮到点还没装好、晚发了。

两种后端要知道的事：

- **remote** 默认白种、不管冷却。`--pay` / `pay=True` 之后，种之前要卡在卡槽里、冷却好、阳光够，种完扣阳光、卡进冷却——想让这一局看起来和真打一样就开它。屋顶上那一格没花盆会先垫一个。
- **input** 是发点击，游戏的规则全都算数，鼠标和窗口也有影响（`pvztools window info | front | calibrate`）。
- 选卡：写植物编号或名字。`pvztools chooser pick 1 16 14 --yes` 是点卡；加 `--remote` 是内存选卡（Python 里 `game.memory_chooser`），`play --seeds ... --remote` 用的也是它。只有内存选卡能选模仿者：写「植物编号 + 49」、Python 里 `(植物, True)`，或者 `模仿者寒冰菇` / `imitater:ice-shroom`。模仿者选卡是新加的，还没在实机上试过：第一次用要盯着。

## 5. 实机上的规矩

每一条都是崩过一次、卡死过一次，或者在用户账号上出过意外换来的。

1. **同一时间只有一个操控者。** 第二个要控制权的 `attach` 会被拒绝。不要绕，也不要两个脚本同时对着一个游戏。
2. **实机跑的时候用户在场。** 不开无人看着的重复跑或长时间跑；没人要求的不跑。
3. **游戏窗口失去焦点会暂停。** `pvztools mod background on --patch --yes`（或 `game.cheats.background = True`）让它接着跑；`play` 自己会开。录画面时提醒用户别把鼠标停在游戏窗口上。
4. **出了对话框就停。** 调用抛出对话框类的错误（`ChooserDialogError`、`AwardNeedsUser`），或者游戏弹了框，得由人去点。不要盲点，不要重试。有些界面会再打开一个界面、在调用里面等着（某几关之后的商店、重选卡的警告）；包里认得的会直接拒绝。
5. **远程调用超时，或者说线程可能还在跑，就停。** 如实报告，不要重试。`game.close()` 会还原所有补丁。
6. **界面刚切换的那一下不要写东西**（关卡到选卡、选卡到关卡）。等新界面就绪再动；`play` 和 `campaign` 已经这样做了。
7. **用户的账号是真的。** Steam 版里，修改器造出来的局面照样发成就，金币和记录也会存盘。凡是结果不是玩家自己打出来的，先说清楚，并提议开 `pvztools mod no-achievements on --patch --yes`（`game.cheats.no_achievements = True`）。一棵植物都不种就过关，会拿到「没用某某」那几个成就。跑完如实报改了什么（金币、记录、成就）。
8. **长时间或有风险的跑之前，建议用户先把存档文件夹复制一份。**
9. **旗数低的时候不是 869。** 大约 100 面旗以下，植物常常自己就把一波提前打完，炮会因为没装好而晚发，这是正常的。
10. **哪些验证过、哪些没有，要说清楚。** 轨道 lint 没报错不等于打过。带随机的事，打一轮说明不了什么。

## 6. 常见问法

- 「这条轨道对不对？」——`track lint`，再拿真实的炮位 `track expand`，两个输出都看。
- 「场上有什么 / 炮还要多久？」——`read`、`cobs`。
- 「把这套阵摆上」——先 `lineup show`，用户同意后 `lineup place ... --remote --yes`。
- 「打这一关 / 这一轮」——`play`；连着推冒险关用 `campaign N`（`--brute` 是不打直接清关：先提醒成就的事）。
- 「下一轮出哪些僵尸？」（生存模式）——`pvztools.schema.survival_spawn`；它要游戏里的种子值，见模块开头的说明。
