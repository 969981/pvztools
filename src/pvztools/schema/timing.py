"""Authoritative timing constants (unit: cs = centisecond = 1 game tick).

Sources (see docs/DESIGN.md §5.2 and docs/track-format.md §1):
- cob CD / flight: 3475 and 373 / 378 / roof 373 re-derived from the GOTY exe +
  ``reanim/CobCannon.reanim`` (see the comments below); first taken from AvZ
  ``dsl`` GetEffectOffset and the PvZ-Emulator cob state machine
- ice / doom activation: AvZ (night 100, day 299 incl. coffee bean), imitater +320
- cherry / jalapeno: AvZ DSL effect offset -100 (i.e. effect 100cs after plant);
  squash: -182 (AvZ ``shorthand_240713.h`` ``W(row,col)``)
- card CDs: PvZ-Emulator ``plant::CD_TABLE``
- wave mechanics: PvZ-Emulator ``system/spawn.cpp`` + pvzscripts extra.py
- 运算量: 白菜《pvz轨道理论1》
Values marked TODO_VERIFY are community numbers not yet cross-checked in code.
"""
from __future__ import annotations

from typing import Optional

from .enums import PlantType, Scene

__all__ = [
    "COB_CD",
    "COB_FLIGHT_LAND",
    "COB_FLIGHT_WATER",
    "COB_FLIGHT_ROOF",
    "COB_FLIGHT_ROOF_AVZ",
    "cob_flight",
    "ICE_ACTIVATE_NIGHT",
    "ICE_ACTIVATE_DAY",
    "IMITATER_EXTRA",
    "ASH_EFFECT",
    "SQUASH_EFFECT",
    "FODDER_CD",
    "ICE_SLOW_DURATION",
    "ICE_SLOW_DURATION_PROJECTILE",
    "ICE_REFREEZE_MIN",
    "ICE_REFREEZE_MAX",
    "CARD_CD",
    "card_cd",
    "PLANT_COST",
    "plant_cost",
    "CARD_PRECHARGE",
    "DOOM_CRATER_CS",
    "JACK_OPEN_EARLY",
    "JACK_OPEN_NORMAL",
    "JACK_EARLY_ONE_IN",
    "JACK_POP_CS",
    "BLAST_LADDER_REACH",
    "DOOM_LADDER_REACH",
    "replant_interval",
    "REPLANT_EXTRA",
    "WAVE_MIN_LEN",
    "WAVE_NATURAL_MIN",
    "WAVE_NATURAL_MAX",
    "HUGE_WAVE_COUNTDOWN",
    "HUGE_WAVE_RED_TEXT",
    "FINAL_WAVE_COUNTDOWN",
    "FIRST_WAVE_COUNTDOWN",
    "AL_PER_REFRESH",
    "GIANT_SPAWN_COVER_CS",
    "SLOW_INTERCEPT_DELAY_CS",
    "unified_intercept_ok",
    "REFRESH_RATIO_MIN",
    "REFRESH_RATIO_MAX",
    "REFRESH_DELAY",
    "REFRESH_NO_JUDGE",
    "effect_offset",
    "seconds_or_cs",
]

# --- cob cannon -------------------------------------------------------------
#: 一门炮从开火到能再开火。年度版 1.2.0.1096 自查，三段都对上：
#: - 发射 350：开火（@0x46D1F0）把状态设成 0x26、放 ``anim_shooting``，倍速 12；
#:   ``Plant::UpdateShooting``（@0x46AC50）要等射击计数归零**且**动画放完一遍才把
#:   状态改成 0x23。动画长度在资源包 ``reanim/CobCannon.reanim`` 里：42 帧 ÷ 12 帧/秒
#:   = 3.5 秒 = 350。
#: - 空膛 3000：同一处改成 0x23 时把状态倒计时设成 3000（exe 里写死）。
#: - 充能 125：倒计时归零后（@0x4673D0）状态 0x24、放 ``anim_charge``，倍速 12，
#:   放完一遍才转 0x25（可开火）。``anim_charge`` 15 帧 ÷ 12 = 125。
#: 350 + 3000 + 125 = 3475，与社区实测一致。
COB_CD = 3475
#: 开火到落地（陆路、落点有僵尸）。年度版自查：
#: - 开火把射击计数设成 206，``UpdateShooting`` 每拍先减 1，减到 1 那拍
#:   ``Plant::Fire`` 出弹（弹体 0xB，竖直速度 -8，无加速度）：第 205 拍出膛。
#: - ``Projectile__UpdateLobMotion``（@0x4754A0）：每拍先看高度是否已低于 -700，
#:   是则把竖直速度改成 +8、挪到目标上空；8 像素/拍往上 88 拍到 -704。
#: - 往下 8 像素/拍，高度越过 -60（落地阈值）的那一拍判定命中：再 81 拍。
#: 205 + 88 + 81 - 1（出膛那一拍弹体已更新一次）= 373。泳池 3-4 路阈值 +40 → 378，见下。
#: 越过 -60 后若没碰到僵尸，玉米炮弹要等高度越过 -40 才炸（同一函数里 0xB 的特判），
#: 即落点空着时再晚 3 拍（376）——反编译读出来的，**没实测**。
COB_FLIGHT_LAND = 373
#: 泳池/迷雾 3-4 路：比陆地多 5 帧。来源不是"水路特殊"，而是
#: ``Projectile__UpdateLobMotion`` @0x004754a0 里泳池行给落地阈值 ``+40.0``，
#: 40px ÷ 8px/帧 = 5 帧。（落地阈值本身是 -60.0，换向阈值 -700.0。）
COB_FLIGHT_WATER = 378
#: 屋顶/月夜：**与陆地相同**。屋顶斜坡不影响玉米炮的飞行时间。
#:
#: 依据（年度版 1.2.0.1096，自查）：抛物线弹体每帧会把地形高度差 delta 同时加到
#: mPosY、从 mPosZ 里减掉（@0x475CA0），而落地判定看的正是
#: mPosZ——所以斜坡本来是会改变飞行时间的。**但玉米炮弹被显式排除**：
#: 弹体类型（+0x5C）是 0xB 时 delta 直接置 0。
#: 0xB 就是玉米炮弹：植物开火（@0x46D2A0）里植物 0x2F（玉米加农炮）发的弹体是 0xB。
#: 同一处还交叉验证了整个弹体枚举（寒冰射手→1、冰西瓜→5，与弹体伤害标志里的冰伤吻合）。
#:
#: ⚠️ 曾经写作 387（来自 AvZ）。AvZ 面向的是**原版 1.0.0.1051**，而上面那条
#: COBBIG 特判是否存在于 1051 无从核对（手头没有该 exe）。若哪天要支持 1051，
#: 这个值要按 profile 分支，见 :data:`COB_FLIGHT_ROOF_AVZ`。
COB_FLIGHT_ROOF = COB_FLIGHT_LAND  # 373
#: AvZ 给出的屋顶飞行时间（pvzscripts 另给逐列 359..373）。**在年度版上是错的**，
#: 保留仅供对照与将来支持 1051 时参考。
COB_FLIGHT_ROOF_AVZ = 387
COB_CARD_CD = 5000


def cob_flight(scene: Scene, row: Optional[int] = None) -> int:
    """Flight time from firing to landing, by landing row/scene."""
    if scene in (Scene.ROOF, Scene.MOON):
        return COB_FLIGHT_ROOF
    if row is not None and row in scene.water_rows:
        return COB_FLIGHT_WATER
    return COB_FLIGHT_LAND


# --- cards ------------------------------------------------------------------
ICE_ACTIVATE_NIGHT = 100  # mushroom awake: plant -> effect
ICE_ACTIVATE_DAY = 299  # plant + coffee bean
IMITATER_EXTRA = 320  # imitater card: extra delay before the real card appears
ASH_EFFECT = 100  # cherry / jalapeno: plant -> explode
SQUASH_EFFECT = 182  # squash: plant -> land (AvZ ``W(row,col)`` = At(-182_cs))
#: 冰菇（与掉进泳池）造成的全场减速时长。``Zombie::ApplyChill`` (0x00545430) 是
#: ``mChilledCounter = max(现值, param ? 2000 : 1000)`` —— **max 抬底，不是赋值**，
#: 且全库没有任何路径能写到 2000 以上，所以 2000 确为可达上限。
ICE_SLOW_DURATION = 2000
#: ⚠️ 冰系**弹丸**（寒冰射手 projectile 1 / 冰西瓜 5）的减速只有一半时长。
#: 判据是伤害标志 ``&4``（``Projectile::GetDamageFlags`` 0x00475240）。
#: 阵型里的减速若来自寒冰射手而非冰菇，一切「20 秒」的推算都要换成 10 秒。
ICE_SLOW_DURATION_PROJECTILE = 1000
ICE_FREEZE_MIN, ICE_FREEZE_MAX = 400, 600  # 未减速僵尸: 400+Rand(201)
#: ⚠️ 冻结计时 ``mIceTrapCounter`` (+0xb4) 是**无条件覆盖赋值**（不像
#: ``mChilledCounter`` 用 max）——对一个刚被冻 580 帧的僵尸再放一次冰，冻结时间
#: 会被**缩短**到 300~400。另有第三条分支：**水中**僵尸 (+0xbd) 固定冻 300，不掷骰。
#: 以上均见 ``Zombie::HitIceTrap`` (0x00546e90)。
#: 已经处于减速状态的僵尸再吃一次冰，冻结时间更短（《新轨道读本 3》「冰的效果」：
#: 一次冰冻 4~6 秒，**二次冰冻 3~4 秒**；两种情形的总效果时长都是 20 秒
#: ``ICE_SLOW_DURATION``，冻结之后的剩余时间是减速）。
#: 排冰波时这条会改变「这一冰能把僵尸按住多久」，进而影响可用波长。
ICE_REFREEZE_MIN, ICE_REFREEZE_MAX = 300, 400

#: 种子卡的**表值** CD，逐项 dump 自年度版 1.2.0.1096 的 ``gPlantDefs.mRefreshTime``
#: （结构体基址 0x00726978，stride 0x24，字段 +0x14）。全表只有三档：
#: **750 / 3000 / 5000**，即游戏里的快 7.5s / 慢 30s / 极慢 50s 三种冷却。
#:
#: ⚠️ 这张表曾经是错的：早先照抄二手资料，把 20 种「快速冷却」植物（寒冰射手、
#: 双发、大喷菇、三线、地刺、火炬树桩、仙人掌、三叶草、裂荚、杨桃、磁力菇、
#: 卷心菜投手、玉米投手、咖啡豆、大蒜、雨伞叶、西瓜投手、墓碑吞噬者、胆小、
#: 血口）记成了 3000。真 3000 只有 10 项。
#:
#: **表值 ≠ 两次种植的最小间隔。** ``SeedPacket::Update`` (0x00495880) 里计数器
#: 从 0 每帧自增，判定用 ``jle``（严格大于才算就绪），所以实际间隔是
#: **表值 + 1**——这正是《新轨道读本 5》4.2 说的「卡的精确 CD 不是 5000 而是
#: 5001」。要那个量请用 :func:`replant_interval`。
#:
#: 另一个边界：``SeedPacket::SetPacketType`` (0x004981d0) 开局预充，5000 档填
#: 3500、3000 档填 2000，所以**开局首次可用**是 3501 / 2001，不适用上面的规则。
#: 生存模式从第二轮起没有预充（见 :data:`CARD_PRECHARGE`），卡进场就能用。
CARD_CD = {
    # --- 5000（12 项）：灰烬、大型蘑菇、全部升级植物 ---
    PlantType.CHERRY_BOMB: 5000,
    PlantType.ICE_SHROOM: 5000,
    PlantType.DOOM_SHROOM: 5000,
    PlantType.JALAPENO: 5000,
    PlantType.GATLING_PEA: 5000,
    PlantType.TWIN_SUNFLOWER: 5000,
    PlantType.GLOOM_SHROOM: 5000,
    PlantType.CATTAIL: 5000,
    PlantType.WINTER_MELON: 5000,
    PlantType.GOLD_MAGNET: 5000,
    PlantType.SPIKEROCK: 5000,
    PlantType.COB_CANNON: 5000,
    # --- 3000（10 项）：只有这些是慢速冷却 ---
    PlantType.WALL_NUT: 3000,
    PlantType.POTATO_MINE: 3000,
    PlantType.HYPNO_SHROOM: 3000,
    PlantType.SQUASH: 3000,
    PlantType.TANGLE_KELP: 3000,
    PlantType.TALL_NUT: 3000,
    PlantType.SEA_SHROOM: 3000,
    PlantType.PLANTERN: 3000,
    PlantType.PUMPKIN: 3000,
    PlantType.MARIGOLD: 3000,
}

#: 快速冷却档（27 项）。名字沿用「垫材」是历史习惯——实际上这一档远不止垫材，
#: 大部分常规植物都在这里。
FODDER_CD = 750
for _p in (
    PlantType.PEASHOOTER,
    PlantType.SUNFLOWER,
    PlantType.SNOW_PEA,
    PlantType.CHOMPER,
    PlantType.REPEATER,
    PlantType.PUFF_SHROOM,
    PlantType.SUN_SHROOM,
    PlantType.FUME_SHROOM,
    PlantType.GRAVE_BUSTER,
    PlantType.SCAREDY_SHROOM,
    PlantType.LILY_PAD,
    PlantType.THREEPEATER,
    PlantType.SPIKEWEED,
    PlantType.TORCHWOOD,
    PlantType.CACTUS,
    PlantType.BLOVER,
    PlantType.SPLIT_PEA,
    PlantType.STARFRUIT,
    PlantType.MAGNET_SHROOM,
    PlantType.CABBAGE_PULT,
    PlantType.FLOWER_POT,
    PlantType.KERNEL_PULT,
    PlantType.COFFEE_BEAN,
    PlantType.GARLIC,
    PlantType.UMBRELLA_LEAF,
    PlantType.MELON_PULT,
    #: 模仿者自己这一行是 750，但它**实际用被模仿植物的 CD**——
    #: ``GetRefreshTime`` (0x0046e3a0) 与 ``SeedPacket::WasPlanted`` (0x00497560)
    #: 都是 ``if (type == 0x30 && imitaterType != -1) 取 imitaterType 那一行``。
    #: 所以别直接拿 ``CARD_CD[IMITATER]`` 当模仿冰的 CD，用 :func:`card_cd`
    #: 的 ``imitating`` 参数。
    PlantType.IMITATER,
):
    CARD_CD[_p] = FODDER_CD

#: 计数器从 0 上数、判定用严格大于，所以实际最小重种间隔比表值多一帧。
REPLANT_EXTRA = 1


def replant_interval(plant: PlantType,
                     imitating: Optional[PlantType] = None) -> int:
    """同一张卡**两次种植之间的最小间隔**（帧）。

    = :func:`card_cd` + 1。依据 ``SeedPacket::Update`` (0x00495880)：
    ``inc [edi+0x24]; cmp eax,[edi+0x28]; jle 未就绪`` —— 计数器由
    ``SeedPacket::MouseDown`` (0x00496c30) 清零后从 0 上数，要**严格大于**
    表值才算恢复。

    >>> replant_interval(PlantType.ICE_SHROOM)
    5001
    >>> replant_interval(PlantType.PEASHOOTER)
    751

    ⚠️ 不适用于开局首次使用（预充过，见 :data:`CARD_CD`），也不适用于传送带、
    老虎机（模式 0x12）与 Last Stand（模式 0x1f）。
    """
    return card_cd(plant, imitating) + REPLANT_EXTRA


def card_cd(plant: PlantType, imitating: Optional[PlantType] = None) -> int:
    """卡片 CD 的**表值**（帧）。

    ``imitating`` 给出模仿者所模仿的植物——模仿卡的 CD 等于被模仿植物的 CD，
    不是模仿者自己那一行的 750。
    """
    if plant == PlantType.IMITATER and imitating is not None:
        return card_cd(imitating)
    return CARD_CD.get(plant, FODDER_CD)


#: 阳光价格，逐项 dump 自年度版 1.2.0.1096 的 ``gPlantDefs.mSeedCost``（基址 0x00726978，
#: stride 0x24，字段 +0x10），下标 = 植物编号 0..48。模仿者（48）自己那一行是 0：
#: 模仿卡的价格是被模仿植物的价格。
PLANT_COST = (
    100, 50, 150, 50, 25, 175, 150, 200, 0, 25,
    75, 75, 75, 25, 75, 125, 25, 50, 325, 25,
    125, 100, 175, 125, 0, 25, 125, 100, 125, 125,
    125, 100, 100, 25, 100, 75, 50, 100, 50, 300,
    250, 150, 150, 225, 200, 50, 125, 500, 0,
)
#: 生存无尽（模式 11..15）里紫卡每多一株贵多少（``Board::GetCurrentPlantCost`` 0x004216d0：
#: 表价 + 50 × 场上同种植物的株数；只对 40..47 这八种升级植物）。
UPGRADE_SURCHARGE = 50
_UPGRADES = frozenset(range(40, 48))


def plant_cost(plant: PlantType, imitating: Optional[PlantType] = None, *,
               copies_on_board: int = 0, survival_endless: bool = False) -> int:
    """种一株要花的阳光。``imitating`` 同 :func:`card_cd`；``survival_endless`` 为真时
    升级植物按场上已有的同种株数 ``copies_on_board`` 加价（每株 50）。"""
    if plant == PlantType.IMITATER and imitating is not None:
        return plant_cost(imitating, copies_on_board=copies_on_board, survival_endless=survival_endless)
    pid = int(plant)
    cost = PLANT_COST[pid] if 0 <= pid < len(PLANT_COST) else 0
    if survival_endless and pid in _UPGRADES:
        cost += UPGRADE_SURCHARGE * max(0, int(copies_on_board))
    return cost


#: 开局预充（``SeedPacket::SetPacketType`` 0x004981d0）：表值 -> 开局时计数器的初值。
#: 5000 档从 3500 数起、3000 档从 2000 数起，750 档开局就能用。
#: **生存模式里只有第一轮这样**：同一个函数先看 ``[[Board+0x178]+0x6C]``（已完成的轮数），
#: ≥ 1 就跳过预充——无尽第 2 轮起所有卡一进场就是亮的。
CARD_PRECHARGE = {5000: 3500, 3000: 2000}


#: 核坑留多久：毁灭菇炸完在自己那一格放一个坑，计时器写 18000（``Plant::DoSpecial`` 毁灭菇
#: 分支，0x0046cf2x：``AddACrater(...)->mGridItemCounter = 18000``）。坑没消之前那一格什么都种不了。
DOOM_CRATER_CS = 18000
#: 爆炸顺带清掉多远的梯子（``Board::KillAllZombiesInRadius`` 0x00421460 的后半段：以爆心所在的
#: 格子为中心，行、列都在 ±N 格内的梯子全部拿掉）。樱桃、玉米炮 N = 1，毁灭菇 N = 3。
#: 火爆辣椒不走这个函数：它直接把自己那一路的梯子全烧掉（0x0046c900）。
BLAST_LADDER_REACH = 1
DOOM_LADDER_REACH = 3


#: 小丑从出生到开盒（拍），年度版 1.2.0.1096 程序里读的：
#: - ``Zombie::ZombieInitialize`` 小丑分支（0x53757D）：距离 = 450 + Rand(300)；Rand(20) == 0 时距离 ÷ 3；
#:   开盒计时 = (int)(距离 ÷ 速度) × 2。
#: - 速度（0x539270）：小丑和橄榄球一档，RandRangeFloat(0.66, 0.68)。
#: 所以二十只里有一只早开：440–754；其余 1322–2268。
#: - ``Zombie::UpdateZombieJackInTheBox``（0x53B2D0）：计时到 0 先放开盒动画，计时器写 110，放完才炸。
#:   最早爆炸 = 440 + 110 = 550，就是 ``schema.threats`` 里小丑那一行。
JACK_OPEN_EARLY = (440, 754)
JACK_OPEN_NORMAL = (1322, 2268)
JACK_EARLY_ONE_IN = 20
JACK_POP_CS = 110


# --- waves ------------------------------------------------------------------
WAVE_MIN_LEN = 601  # activation earliest at 401 + 200 countdown
WAVE_NATURAL_MIN = 2500  # next_wave = rand(600) + 2500 when not activated
WAVE_NATURAL_MAX = 3099
HUGE_WAVE_COUNTDOWN = 4500  # w9 / w19 countdown after refresh
HUGE_WAVE_RED_TEXT = 750  # "A huge wave..." fade before w10 / w20
FINAL_WAVE_COUNTDOWN = 5500  # w20
FIRST_WAVE_COUNTDOWN = 600  # level start; first wave earliest -599
#: 旗帜波（w9/w19）刷出到下一波刷出的**最大**间隔。
#: 别用 4500+750 合成——``Board::UpdateZombieSpawning`` (0x004171f0) 里倒计时要
#: 数到 **==5** 才挂红字段，所以是 (4500-5) + 750 = 5245，不是 5250。
#: 这也消掉了仓库内的一处不一致：``season.DEFAULT_TAIL_CS`` 早就是 5245。
#: 注意这是**上界**：同一段里的压缩规则（已过 >400 帧且本波血量达标且剩余 >200
#: 就钳到 200）在旗帜波前照样触发。
HUGE_WAVE_MAX_LEN = HUGE_WAVE_COUNTDOWN - 5 + HUGE_WAVE_RED_TEXT  # 5245

#: 刷新判定（《新轨道读本 1. 初来乍到》，Crescebdo / 渐强）：
#: 每波刷新时游戏随机 roll 一个「刷新比例」，介于 0.5~0.65；当**本波剩余僵尸
#: 血量比**低于这个比例时判定可刷新，再过 2 秒（``REFRESH_DELAY``）刷出下一波。
#: 刷新后前 4 秒（``REFRESH_NO_JUDGE``）不做判定。
#:
#: 这两条合起来正是 ``WAVE_MIN_LEN`` 的由来（4+2=6 秒），也是运算量理论的
#: 物理基础：要刷新就得把血量打到比例以下，而「2 al = 1 re」是对它的经验归纳。
REFRESH_RATIO_MIN = 0.50
REFRESH_RATIO_MAX = 0.65
REFRESH_DELAY = 200        # 判定可刷新 -> 实际刷出
REFRESH_NO_JUDGE = 400     # 刷新后这段时间内不判定

AL_PER_REFRESH = 2  # 白菜: 2 al = 1 re

# --- 拦截阵：协调减速红眼（《新轨道读本 4》第 4 章）------------------------
#: 刷新后这个时机生效的炮，可以确保**最慢入场的巨人**也被炸到（原文测算）。
GIANT_SPAWN_COVER_CS = 225
#: 减速 PD 中 D 的延迟（原文「约为 220cs」）。连拦成立的关键就在于
#: ``GIANT_SPAWN_COVER_CS - 20 = 205`` 与它非常接近。
SLOW_INTERCEPT_DELAY_CS = 220


def unified_intercept_ok(ice_wave_cs: int, activate_cs: int) -> bool:
    """**统拦**是否成立：等减速巨人恢复原速后再统一拦截。

    冰的减速效果只有 :data:`ICE_SLOW_DURATION` = 20 秒，所以只要「冰波波长 +
    下一个加速波的激活时机」够到 20 秒，场上就不存在减速红眼，也就没有
    *状态不一致* 的问题，可以直接 PD 走人。

    原文例阵 ME 十三炮 S5 ``IP-PPD | PPD | PPD | PPD (17, 6, 6, 6)``：冰波拖到
    17 秒，加速波刷新后 3 秒激活，17+3 = 20 秒，恰好够到。

    >>> unified_intercept_ok(1700, 300)
    True
    >>> unified_intercept_ok(1600, 300)
    False

    局限：对冰波长度有硬性要求，ch6 那种超短冰波根本够不着——那时要改用
    **连拦**（``PD | BD``）。

    ⚠️ 这里的 20 秒是**冰菇**的减速时长。若阵型里的减速来自寒冰射手/冰西瓜，
    只有 :data:`ICE_SLOW_DURATION_PROJECTILE` = 10 秒，门槛要减半。
    """
    return ice_wave_cs + activate_cs >= ICE_SLOW_DURATION



def is_huge_wave(wave: int) -> bool:
    return wave in (10, 20)


def is_closing_wave(wave: int) -> bool:
    return wave in (9, 19, 20)


# --- effect <-> operation axis ---------------------------------------------
def effect_offset(
    kind: str,
    scene: Scene,
    row: Optional[int] = None,
    imitater: bool = False,
    variant: Optional[str] = None,
) -> int:
    """How many cs *before* the effect time the operation must be issued.

    ``operation_cs = effect_cs - effect_offset(...)``.
    kind: "cob" | "ice" | "doom" | "ash" | "fodder"; ``variant`` only
    matters for ash (``"squash"`` lands 182cs after planting, cherry /
    jalapeno explode after 100cs).
    """
    if kind == "cob":
        return cob_flight(scene, row)
    if kind in ("ice", "doom"):
        base = ICE_ACTIVATE_DAY if scene.is_day else ICE_ACTIVATE_NIGHT
        return base + (IMITATER_EXTRA if imitater else 0)
    if kind == "ash":
        base = SQUASH_EFFECT if variant == "squash" else ASH_EFFECT
        return base + (IMITATER_EXTRA if imitater else 0)
    return 0


def seconds_or_cs(value: float) -> int:
    """Community length convention: <=100 means seconds, else cs."""
    if value <= 100:
        return int(round(value * 100))
    return int(round(value))
